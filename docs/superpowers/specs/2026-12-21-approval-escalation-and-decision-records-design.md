# Approval escalation (A-01) and decision records (A-06): design

Date: 21 Dec 2026. Hazard log actions A-01 (H-01, H-13) and A-06 (H-01, H-18). The user approved the order A-10 →
A-01 → A-06 and asked for the work to start; the calls below are the development team's, made to fit the hazard log.

## Why

An emergency routing does nothing until an authorised person approves it (H-01). If the approver is busy, the
proposal can wait unseen while the patient waits for CT. Separately, nobody can tell today whether proposals are
checked or waved through (automation bias, H-18), or how long emergencies wait for a decision.

## A-01: escalate an emergency routing that waits too long

- **Department setting** `approval_escalate_min`: minutes an emergency routing may wait for approval before the
  alert repeats. Default 3, allowed 1–30, set with the department's other settings (audited). Migration 0008 adds
  the column (idempotent, like 0005).
- **When the wait starts.** At the first proposal for the case, or at the first proposal after its last
  rejection. Re-previews (ETA change, readiness) do not restart it.
- **Escalation.** At each whole multiple of the setting (3, 6, 9 … min), a critical alert to staff: the case is
  still waiting, for how long, and that any other radiologist or chief radiographer can approve or reject it now
  (the second approver). One alert per level per wait; an event is logged. It stops when the case is approved,
  rejected or stood down. It never approves, rejects or changes anything.
- **Board timer.** A proposed case on the emergency board shows "waiting for approval m:ss", red once past the
  setting, with the second-approver line. The brief carries `awaiting_since` (department minute).

## A-06: record and report approval decisions

- **Override.** When staff force a room (`preview` with `force_machine`) different from the software's own last
  pick, the plan records `solver.override = {forced_machine, software_pick}`. The case keeps `software_pick` across
  forced re-previews.
- **Report** `GET /api/v1/analytics/approval-measures` (same permission as referral measures; counts and minutes,
  no patient identifiers) for the service day:
  - proposals by kind, and their outcome: approved, rejected, rolled back, expired, still waiting;
  - overrides approved;
  - emergency approval wait (department minutes): n, median, P90, max, number over the setting; waiting now;
  - escalations sent;
  - decisions by role;
  - approvals made within 10 seconds of the proposal being created (wall clock): a signal to look at, not proof
    of an unchecked approval.
- **Panel** beside the referral measures (Thai/English).

## Not in scope

Named approvers and who may approve (A-04), second sign-in factor (A-03), alerts outside the browser (A-09).

## Tests (written first)

Escalation fires at the setting and its multiples, once per level; restarts after a rejection; stops once decided;
never changes the case; the setting is validated and audited; the board shows the timer and the overdue state;
overrides are recorded only when the forced room differs; the report counts each outcome and the waits; the
report refuses roles without the permission.

## As built (21 Dec 2026)

- Migration 0008 adds `department_settings.approval_escalate_min` (default 3), `emergency_cases.awaiting_since` and
  `approval_escalations`, and `schedule_approvals.waited_min` (the wait an emergency decision ended). All idempotent.
- The check runs at each live clock advance (`engine.advance` with live notifications on), not during a scenario's
  fast-forward; a case left waiting through a fast-forward gets one alert for its current level at the next advance.
- Plans are immutable once written, so the override goes into `create_plan(..., override=...)`; the software's pick
  is kept in the case analysis as `software_pick`.
- A quick approval is measured from the plan's creation to the decision, on the wall clock.
- The report's text keys use the `am.` prefix; the kinds the approval panel already names reuse its `appr.kind.*`
  labels so the same proposal reads the same everywhere.
- Hazard log: the stale-approval test, escalation and decision records are cited under H-01, H-03, H-13 and H-18.
  Residual ratings are unchanged: H-01 and H-13 wait for an alert channel outside the browser (A-09), H-18 for the
  department choosing who may approve (A-04).
