"""Emergency intake and routing proposals (Case 1 / Case 2). Commit only on human approval.

An emergency is registered at the ED door or announced before arrival (a pre-alert from an ambulance crew or a
referring hospital, with an expected arrival time). A pre-alert is routed like any emergency; once a human approves
the proposal the chosen room is held for the announced arrival. The CT-readiness checklist (contrast safety screen,
kidney function where the pathway waits for it, IV line) shows what still stands between the patient and the scan;
items can be reported before arrival, and only authorised staff may waive one.
"""

from __future__ import annotations

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import catalog as C
from app.core.errors import Conflict, NotFound, SafetyViolation, ValidationFailed
from app.core.timeutil import clock, to_local_iso
from app.models import (
    EmergencyCase,
    ExaminationOrder,
    Hospital,
    PreparationTask,
    QueueEntry,
    SchedulePlan,
    User,
)
from app.scheduler.emergency import analyse
from app.scheduler.state import build_state, ed_readiness_min
from app.services import department as D
from app.services.audit import audit
from app.services.clock import SimNow
from app.services.events import emit, log_event
from app.services.intake import attach_truth, create_exam, create_patient, day_seq, next_code
from app.services.notifications import notify
from app.services.predictions import refresh_estimates
from app.services.schedule import create_plan, run_optimizer
from app.simulation.synthetic import sample_truth

READINESS_KINDS = ("screening", "lab_egfr", "iv_cannulation")
READINESS_LABEL = {"screening": "Contrast safety screen", "lab_egfr": "Kidney function (eGFR)",
                   "iv_cannulation": "IV line", "team_briefed": "CT team briefed"}
CASE_TYPE_LABEL = {
    "both_idle": "both CT rooms free",
    "case1": "one CT room frees up sooner",
    "case2": "both CT rooms busy with similar time left",
    "single": "only one CT room compatible",
}
ACTIVE = ("received", "proposed", "approved", "rejected")


def lc(label: str) -> str:
    """Lower-case a label for use mid-sentence, keeping acronyms ("IV line", "eGFR") intact."""
    return label if len(label) > 1 and label[1].isupper() else label[:1].lower() + label[1:]
ETA_MAX_MIN = 180.0


def readiness(case: EmergencyCase, ex: ExaminationOrder) -> list[dict]:
    """The CT-readiness checklist: per item ready / pending / in progress / done / waived / not awaited / not needed."""
    tasks = {t.kind: t for t in ex.prep_tasks}
    items = []
    for kind in READINESS_KINDS:
        task = tasks.get(kind)
        note = task.note if task is not None else None
        if not ex.contrast:
            state = "not_needed"
        elif task is not None:
            state = task.status
        elif kind == "lab_egfr" and not ex.patient.egfr_recent:
            # No task and no result: the department's rule when this patient was registered did not wait for one.
            # Read from the case, not today's rule, so a later rule change never turns this into "ready".
            state, note = "not_awaited", "this pathway does not wait for a result (department protocol)"
        else:
            state, note = "ready", "reported at registration"
        items.append({"kind": kind, "label": READINESS_LABEL[kind], "state": state, "note": note,
                      "est_min": task.est_min if task is not None and state in ("pending", "in_progress") else None,
                      "can_waive": kind == "lab_egfr" and state in ("pending", "in_progress")})
    briefed = case.status in ("approved", "in_scan", "completed")
    items.append({"kind": "team_briefed", "label": READINESS_LABEL["team_briefed"],
                  "state": "done" if briefed else "pending",
                  "note": "on approval of the routing" if not briefed else None, "est_min": None, "can_waive": False})
    return items


def emergency_brief(case: EmergencyCase, ex: ExaminationOrder, now: SimNow, target_min: float | None = None,
                    escalate_min: int | None = None) -> dict:
    """What the live screens show for an emergency (no routing analysis)."""
    m = now.minutes
    arrived = ex.arrived_at is not None
    door = m(case.door_at)
    pending = case.status in ACTIVE and case.actual_door_to_ct is None
    return {
        "id": case.id, "code": case.code, "type": case.emergency_type, "status": case.status, "door": door,
        "case_type": case.case_type, "recommended_machine": case.recommended_machine_id,
        "machine_id": ex.assigned_machine_id, "proposed_plan_id": case.proposed_plan_id,
        "approved_plan_id": case.approved_plan_id, "predicted_door_to_ct": case.predicted_door_to_ct,
        "actual_door_to_ct": case.actual_door_to_ct, "exam_id": ex.id, "pseudo_id": ex.patient.pseudo_id,
        "protocol": ex.protocol_code, "contrast": ex.contrast, "exam_status": ex.status,
        "source": case.source, "prealert": case.prealert_at is not None, "prealert_at": m(case.prealert_at),
        "expected_door": m(case.expected_door_at), "arrived": m(ex.arrived_at),
        "eta_in_min": round(max(0.0, door - now.minute), 1) if not arrived else None,
        "readiness": readiness(case, ex), "ed_readiness_min": round(ed_readiness_min(ex, now), 1),
        "stand_down_reason": case.stand_down_reason,
        "awaiting_since": m(case.awaiting_since) if case.status == "proposed" else None,
        "approval_escalate_min": escalate_min,
        "at_risk": bool(pending and target_min is not None and case.predicted_door_to_ct is not None
                        and case.predicted_door_to_ct > target_min),
    }


def emergency_dict(case: EmergencyCase, now: SimNow) -> dict:
    ex = case.exam
    base = emergency_brief(case, ex, now, None) if ex is not None and ex.patient is not None else {}
    return base | {
        "id": case.id, "code": case.code, "type": case.emergency_type,
        "label": C.EMERGENCY_PROFILES[case.emergency_type]["label"], "status": case.status,
        "door": now.minutes(case.door_at), "door_clock": clock(now.minutes(case.door_at)),
        "case_type": case.case_type, "recommended_machine": case.recommended_machine_id,
        "proposed_plan_id": case.proposed_plan_id, "approved_plan_id": case.approved_plan_id,
        "predicted_door_to_ct": case.predicted_door_to_ct, "actual_door_to_ct": case.actual_door_to_ct,
        "analysis": case.analysis, "exam_id": case.exam_id, "accession": ex.accession if ex else None,
        "pseudo_id": case.patient.pseudo_id if case.patient else None,
        "protocol": ex.protocol_code if ex else None, "contrast": ex.contrast if ex else None,
        "exam_status": ex.status if ex else None, "machine_id": ex.assigned_machine_id if ex else None,
    }


def eta_error_min(seq: int, eta_min: float) -> float:
    """Synthetic arrival error for a pre-alert (actual − announced): a little late on average, wider for longer ETAs.

    An assumption of the simulation, not a measured property of any ambulance service.
    """
    rng = np.random.default_rng(30_000 + seq)  # seq: the exam's number within its day (intake.day_seq)
    return float(max(-0.5 * eta_min, rng.normal(1.0, 1.0 + 0.12 * eta_min)))


def create_emergency(db: Session, *, user: User, emergency_type: str, now: SimNow, door_minute: float | None = None,
                     mobility: str = "stretcher", weight_kg: float | None = None, isolation: bool = False,
                     note: str | None = None, force_machine: str | None = None, eta_min: float | None = None,
                     source: str | None = None, iv_in_situ: bool | None = True, contrast_screened: bool | None = True,
                     egfr_available: bool | None = True) -> tuple[EmergencyCase, SchedulePlan]:
    if emergency_type not in C.EMERGENCY_PROFILES:
        raise ValidationFailed(f"unknown emergency type {emergency_type}")
    prof = C.EMERGENCY_PROFILES[emergency_type]
    prealert = eta_min is not None
    if prealert and door_minute is not None:
        raise ValidationFailed("give either the expected arrival (pre-alert) or the door time, not both")
    if prealert and not 0 < eta_min <= ETA_MAX_MIN:
        raise ValidationFailed(f"expected arrival must be within {ETA_MAX_MIN:.0f} minutes")
    source = source or ("ems" if prealert else "ed")
    if prealert and source == "ed":
        raise ValidationFailed("a pre-alert comes from an ambulance crew (ems) or a referring hospital (referral)")
    door = now.minute + eta_min if prealert else (now.minute if door_minute is None else door_minute)
    if not prealert and door > now.minute + 1e-6:
        raise ValidationFailed("door time cannot be in the future; announce the patient with a pre-alert (eta_min)")
    receiving = db.scalars(select(Hospital).where(Hospital.role == "receiving")).first()
    if receiving is None:
        raise Conflict("receiving hospital not configured")
    # None ("not known yet") is treated conservatively as not confirmed ready so unverified checks are never
    # recorded as done.
    screen_ready = contrast_screened is True
    patient = create_patient(db, hospital_id=receiving.id, category="ER", mobility=mobility, isolation=isolation,
                             weight_kg=weight_kg, egfr=None, egfr_recent=egfr_available, iv_in_situ=iv_in_situ,
                             clinical_note=(note or prof["label"]) + " (synthetic)")
    exam = create_exam(db, patient=patient, protocol=prof["protocol"], contrast=prof["contrast"], priority=1,
                       day=now.day, status="pending_approval", requested_at=now.at(min(door, now.minute)),
                       is_emergency=True, priority_set_by=user.id,
                       priority_reason=f"STAT — emergency triage by {user.role.replace('_', ' ')}",
                       expected_arrival_at=now.at(door) if prealert else None,
                       contrast_screened=screen_ready,
                       await_egfr=D.readiness_rule(db, emergency_type)["await_egfr"])
    reported = {"iv_cannulation": iv_in_situ, "screening": contrast_screened, "lab_egfr": egfr_available}
    for task in exam.prep_tasks:
        if task.kind in reported:
            task.note = "not yet confirmed at registration" if reported[task.kind] is None else "reported not done at registration"
    if not prealert:
        exam.arrived_at = now.at(door)
    rng = np.random.default_rng(10_000 + day_seq(exam))
    truth = attach_truth(db, exam, sample_truth(rng, protocol=prof["protocol"], contrast=prof["contrast"],
                                                mobility=mobility, category="ER", isolation=isolation,
                                                emergency_type=emergency_type))
    if prealert:
        truth.arrival_lateness_min = round(eta_error_min(day_seq(exam), eta_min), 3)
    case = EmergencyCase(code=next_code(db, "er", "ER"), patient_id=patient.id, exam_id=exam.id,
                         emergency_type=emergency_type, door_at=now.at(door), status="received", created_by=user.id,
                         source=source, prealert_at=now.utc if prealert else None,
                         expected_door_at=now.at(door) if prealert else None)
    case.exam, case.patient = exam, patient
    db.add(case)
    db.flush()
    refresh_estimates(exam, patient, emergency_type)
    pending = [lc(READINESS_LABEL[t.kind]) for t in exam.prep_tasks if t.kind in READINESS_KINDS]
    if prealert:
        who = "ambulance crew" if source == "ems" else "referring hospital"
        msg = (f"{case.code} pre-alert from the {who}: {prof['label']} ({patient.pseudo_id}) expected at the ED "
               f"~{clock(door)} (in {eta_min:.0f} min) — routing analysis started")
    else:
        msg = f"{case.code} {prof['label']} at ED door ({patient.pseudo_id}) — routing analysis started"
    if pending:
        msg += f"; not yet ready for CT: {', '.join(pending)}"
    log_event(db, day=now.day, sim_at=now.utc if prealert else now.at(door), kind="emergency.received",
              category="emergency", exam_id=exam.id, message=msg, payload={"case_id": case.id, "prealert": prealert})
    audit(db, user=user, action="emergency.create", entity_type="emergency_case", entity_id=case.id,
          detail={"type": emergency_type, "door": clock(door), "priority": 1, "source": source, "prealert": prealert,
                  "readiness_reported": {"iv_in_situ": iv_in_situ, "contrast_screened": contrast_screened,
                                         "egfr_available": egfr_available},
                  "pending_readiness": [t.kind for t in exam.prep_tasks if t.kind in READINESS_KINDS],
                  "recorded_at": to_local_iso(now.utc)})
    plan = preview(db, case=case, user=user, now=now, force_machine=force_machine)
    return case, plan


def _active(case: EmergencyCase) -> None:
    if case.status not in ACTIVE:
        raise Conflict(f"{case.code} is {case.status.replace('_', ' ')}")


def _repreview_if_open(db: Session, case: EmergencyCase, user: User, now: SimNow) -> None:
    """A proposal not yet approved is recomputed so the approver sees the current arrival and readiness."""
    if case.status in ("received", "proposed", "rejected"):
        forced = (case.analysis or {}).get("forced_machine")
        preview(db, case=case, user=user, now=now, force_machine=forced)


def mark_arrived(db: Session, case: EmergencyCase, *, now: SimNow, at: float, user: User | None) -> None:
    """The pre-alerted patient is at the ED door: door-to-CT is measured from here."""
    ex = case.exam
    if ex.arrived_at is not None:
        raise Conflict(f"{case.code} has already arrived ({clock(now.minutes(ex.arrived_at))})")
    expected = now.minutes(case.expected_door_at) if case.expected_door_at else at
    ex.arrived_at = case.door_at = now.at(at)
    if ex.status == "scheduled":  # approved before arrival: readiness work and transport start now
        ex.status = "arrived"
    diff = at - expected
    log_event(db, day=now.day, sim_at=now.at(at), kind="emergency.arrived", category="emergency", exam_id=ex.id,
              message=(f"{case.code} arrived at the ED door {clock(at)} ({abs(diff):.0f} min "
                       f"{'later' if diff >= 0 else 'earlier'} than announced)"),
              payload={"case_id": case.id, "eta_error_min": round(diff, 2)})
    if user is not None:
        audit(db, user=user, action="emergency.arrived", entity_type="emergency_case", entity_id=case.id,
              detail={"at": clock(at), "eta_error_min": round(diff, 2), "recorded_at": to_local_iso(now.utc)})
    emit(db, {"type": "emergency.arrived", "data": {"id": case.id, "code": case.code}})


def update_eta(db: Session, case: EmergencyCase, *, eta_min: float, now: SimNow, user: User) -> None:
    _active(case)
    ex = case.exam
    if ex.arrived_at is not None:
        raise Conflict(f"{case.code} has already arrived; the arrival time is no longer an estimate")
    if not 0 < eta_min <= ETA_MAX_MIN:
        raise ValidationFailed(f"expected arrival must be within {ETA_MAX_MIN:.0f} minutes")
    old = now.minutes(case.door_at)
    door = now.minute + eta_min
    case.door_at = case.expected_door_at = ex.expected_arrival_at = now.at(door)
    log_event(db, day=now.day, sim_at=now.utc, kind="emergency.eta_updated", category="emergency", exam_id=ex.id,
              message=f"{case.code} expected arrival {clock(old)} → {clock(door)} ({door - old:+.0f} min)",
              payload={"case_id": case.id, "old": round(old, 2), "new": round(door, 2)})
    audit(db, user=user, action="emergency.eta", entity_type="emergency_case", entity_id=case.id,
          detail={"old": clock(old), "new": clock(door), "recorded_at": to_local_iso(now.utc)})
    _repreview_if_open(db, case, user, now)
    emit(db, {"type": "emergency.updated", "data": {"id": case.id, "code": case.code}})


def update_readiness(db: Session, case: EmergencyCase, *, kind: str, action: str, note: str | None, now: SimNow,
                     user: User) -> PreparationTask:
    """Report a readiness item done (before or after arrival), or waive the kidney-function wait (authorised)."""
    _active(case)
    ex = case.exam
    if kind not in READINESS_KINDS:
        raise ValidationFailed(f"unknown readiness item {kind}")
    task = next((t for t in ex.prep_tasks if t.kind == kind), None)
    if task is None:
        raise NotFound(f"{READINESS_LABEL[kind]} is not outstanding for {case.code}")
    if task.status in ("done", "waived"):
        raise Conflict(f"{READINESS_LABEL[kind]} is already {task.status}")
    if action == "waive":
        if kind != "lab_egfr":
            raise ValidationFailed("only the kidney-function wait can be waived")
        if not note or len(note.strip()) < 3:
            raise ValidationFailed("a waiver needs a reason")
    started = now.minutes(task.started_at) if task.started_at else now.minute
    task.status = "done" if action == "done" else "waived"
    task.completed_at, task.completed_by = now.utc, user.id
    task.started_at = task.started_at or now.utc
    task.actual_min = round(max(0.0, now.minute - started), 3)
    task.note = (note or ("reported before arrival" if ex.arrived_at is None else None))
    if task.note:
        task.note = task.note.strip()[:200]
    word = "waived" if action == "waive" else ("reported ready" if ex.arrived_at is None else "done")
    log_event(db, day=now.day, sim_at=now.utc, kind="emergency.readiness", category="emergency", exam_id=ex.id,
              message=f"{case.code} {lc(READINESS_LABEL[kind])} {word} by {user.role.replace('_', ' ')}"
                      + (f" — {task.note}" if task.note and action == "waive" else ""),
              payload={"case_id": case.id, "kind": kind, "action": action})
    audit(db, user=user, action=f"emergency.readiness.{action}", entity_type="emergency_case", entity_id=case.id,
          detail={"item": kind, "note": task.note, "recorded_at": to_local_iso(now.utc)})
    _repreview_if_open(db, case, user, now)
    emit(db, {"type": "emergency.updated", "data": {"id": case.id, "code": case.code}})
    return task


def stand_down(db: Session, case: EmergencyCase, *, reason: str, now: SimNow, user: User) -> None:
    """The announced patient will not come (diverted, ruled out): release the held room. Never once in the room."""
    _active(case)
    ex = case.exam
    if ex.room_in_at is not None:
        raise Conflict(f"{case.code} is already in the CT room")
    case.status, case.stand_down_reason, case.awaiting_since = "cancelled", reason.strip()[:200], None
    ex.status, ex.cancelled_at = "cancelled", now.utc
    q = db.scalars(select(QueueEntry).where(QueueEntry.exam_id == ex.id)).first()
    if q is not None:
        q.status = "removed"
    if case.proposed_plan_id:
        plan = db.get(SchedulePlan, case.proposed_plan_id)
        if plan is not None and plan.status == "proposed":
            plan.status = "expired"
    room = ex.assigned_machine_id or (q.machine_id if q is not None else None) or case.recommended_machine_id
    notify(db, kind="emergency.stood_down", audience="staff", severity="info",
           title=f"{case.code} stood down — {room or 'the room'} no longer held",
           body=f"{case.stand_down_reason}. Routine patients continue; re-optimise if the queue should be re-timed.",
           dedup_key=f"em-standdown:{case.id}", sim_at=now.utc, exam_id=ex.id, payload={"case_id": case.id})
    log_event(db, day=now.day, sim_at=now.utc, kind="emergency.stood_down", category="emergency", exam_id=ex.id,
              machine_id=room, message=f"{case.code} stood down by {user.role.replace('_', ' ')}: {case.stand_down_reason}",
              payload={"case_id": case.id})
    audit(db, user=user, action="emergency.stand_down", entity_type="emergency_case", entity_id=case.id,
          detail={"reason": case.stand_down_reason, "recorded_at": to_local_iso(now.utc)})
    emit(db, {"type": "emergency.updated", "data": {"id": case.id, "code": case.code}})


def brief_team(db: Session, case: EmergencyCase, machine_id: str, now: SimNow) -> None:
    """On approval: tell the CT room what is coming, when, and what is still outstanding."""
    ex = case.exam
    prof = C.EMERGENCY_PROFILES[case.emergency_type]
    door = now.minutes(case.door_at)
    outstanding = [lc(i["label"]) for i in readiness(case, ex) if i["state"] in ("pending", "in_progress")
                   and i["kind"] != "team_briefed"]
    target = D.get(db).door_to_ct_target_min
    arrival = (f"arriving ~{clock(door)}" if ex.arrived_at is None else f"at the ED since {clock(door)}")
    notify(db, kind="emergency.briefing", audience="staff", severity="critical",
           title=f"{case.code} {prof['label']}: {machine_id} held — {arrival}",
           body=(f"{C.PROTOCOLS[ex.protocol_code]['name']}{' with contrast' if ex.contrast else ''}. "
                 f"Predicted door-to-CT {case.predicted_door_to_ct or 0:.0f} min (target {target:.0f}). "
                 + (f"Still outstanding: {', '.join(outstanding)}." if outstanding else "CT-ready on arrival.")),
           dedup_key=f"em-brief:{case.id}", sim_at=now.utc, exam_id=ex.id, payload={"case_id": case.id})


def preview(db: Session, *, case: EmergencyCase, user: User | None, now: SimNow,
            force_machine: str | None = None) -> SchedulePlan:
    if case.status not in ("received", "proposed", "rejected"):
        raise Conflict(f"{case.code} is {case.status}; routing can no longer be changed")
    if case.proposed_plan_id:
        old = db.get(SchedulePlan, case.proposed_plan_id)
        if old is not None and old.status == "proposed":
            old.status = "expired"
    state = build_state(db, now, include_exam_ids={case.exam_id})
    job = next((j for j in state.jobs if j.exam_id == case.exam_id), None)
    if job is None:
        raise NotFound(f"exam for {case.code} is not schedulable")
    if force_machine:
        if force_machine not in job.durations:
            raise SafetyViolation(f"{force_machine} is not compatible with {case.code}")
        job.fixed_machine = force_machine
    door = now.minutes(case.door_at)
    ahead = [j for j in state.jobs if j.is_emergency and j.exam_id != case.exam_id
             and (j.door_at if j.door_at is not None else now.minute) <= door]
    analysis = analyse(job, state.machines, now.minute, ahead=ahead)
    if analysis.recommended_machine is None:
        raise SafetyViolation("no compatible CT machine is available for this emergency", details=analysis.as_dict())
    sol = run_optimizer(state, analysis=analysis, emergency_exam_id=case.exam_id)
    placement = sol.by_exam()[case.exam_id]
    label = C.EMERGENCY_PROFILES[case.emergency_type]["label"]
    # A-06: the software's own pick is kept across forced re-previews; forcing a different room is an override.
    software_pick = (case.analysis or {}).get("software_pick") if force_machine else placement.machine_id
    override = ({"forced_machine": force_machine, "software_pick": software_pick}
                if force_machine and software_pick and force_machine != software_pick else None)
    plan = create_plan(db, state=state, sol=sol, kind="emergency", user=user, emergency_case_id=case.id, override=override,
                       reason=f"{case.code} {label}: route to {placement.machine_id}"
                              + (" (manual override)" if force_machine else ""))
    a = analysis.as_dict()
    opt_d2ct = placement.scan_start - door
    chosen = next((o for o in analysis.options if o.machine_id == placement.machine_id), None)
    if placement.machine_id != analysis.recommended_machine and not force_machine:
        a["rationale"].append(f"whole-queue planner chose {placement.machine_id}: door-to-CT {opt_d2ct:.1f} min "
                              f"vs room comparison pick {analysis.recommended_machine}")
    elif chosen is not None and abs(opt_d2ct - chosen.door_to_ct_p50) > 2.0:
        a["rationale"].append(f"whole-queue planner places it at {clock(placement.start)} on {placement.machine_id}: "
                              f"door-to-CT {opt_d2ct:.1f} min (initial estimate {chosen.door_to_ct_p50:.1f} min)")
    a["optimizer_machine"] = placement.machine_id
    a["optimizer_room_in"] = round(placement.start, 2)
    a["optimizer_scan_start"] = round(placement.scan_start, 2)
    a["agrees_with_analysis"] = placement.machine_id == analysis.recommended_machine
    a["forced_machine"] = force_machine
    a["software_pick"] = software_pick
    if case.status != "proposed" or case.awaiting_since is None:  # a re-preview keeps the wait running (A-01)
        case.awaiting_since, case.approval_escalations = now.utc, 0
    case.status, case.proposed_plan_id, case.case_type = "proposed", plan.id, analysis.case_type
    case.recommended_machine_id = placement.machine_id
    case.predicted_door_to_ct = round(placement.scan_start - door, 2)
    case.analysis = a
    case_label = CASE_TYPE_LABEL.get(analysis.case_type, "routing comparison")
    notify(db, kind="emergency.awaiting_approval", audience="staff", severity="critical",
           title=f"{case.code} {label}: approve routing to {placement.machine_id}",
           body=(f"Door-to-CT estimate {case.predicted_door_to_ct:.1f} min ({case_label}). "
                 f"{plan.changes.get('affected_count', 0)} queued patients re-timed, avg delay "
                 f"{plan.changes.get('avg_delay_min', 0):.1f} min. Human approval required."),
           dedup_key=f"em-approve:{case.id}:{plan.id}", sim_at=now.utc, exam_id=case.exam_id,
           payload={"plan_id": plan.id, "case_id": case.id})
    log_event(db, day=now.day, sim_at=now.utc, kind="emergency.proposed", category="emergency",
              machine_id=placement.machine_id, exam_id=case.exam_id,
              message=(f"{case.code}: {case_label} — proposed for {placement.machine_id}, "
                       f"door-to-CT {case.predicted_door_to_ct:.1f} min (awaiting approval)"),
              payload={"plan_id": plan.id})
    emit(db, {"type": "emergency.proposed", "data": emergency_dict(case, now)})
    return plan


def escalate_overdue_approvals(db: Session, now: SimNow) -> int:
    """A-01: repeat the alert for an emergency routing that has waited longer than the department allows, once at each
    whole multiple of that time, and ask any other authorised person to decide. It never approves, rejects or changes
    the proposal: a person still has to. Returns the number of alerts sent."""
    every = D.escalate_min(D.get(db))
    sent = 0
    for case in db.scalars(select(EmergencyCase).where(EmergencyCase.status == "proposed",
                                                       EmergencyCase.awaiting_since.is_not(None))
                           .order_by(EmergencyCase.id)).all():
        waited = now.minute - now.minutes(case.awaiting_since)
        level = int((waited + 1e-6) // every)
        if level <= (case.approval_escalations or 0):
            continue
        case.approval_escalations = level
        label = C.EMERGENCY_PROFILES[case.emergency_type]["label"]
        room = case.recommended_machine_id or "a room"
        notify(db, kind="emergency.approval_overdue", audience="staff", severity="critical",
               title=f"{case.code} {label}: routing to {room} still waiting for approval ({waited:.0f} min)",
               body=(f"Waiting {waited:.0f} min; the department repeats this alert every {every} min. If the first "
                     "approver is busy, any radiologist or chief radiographer on duty can approve or reject it now on "
                     "the emergency board. Nothing changes until someone does."),
               dedup_key=f"em-overdue:{case.id}:{case.awaiting_since.isoformat()}:{level}", sim_at=now.utc,
               exam_id=case.exam_id, payload={"case_id": case.id, "plan_id": case.proposed_plan_id,
                                              "waited_min": round(waited, 1), "level": level})
        log_event(db, day=now.day, sim_at=now.utc, kind="emergency.approval_overdue", category="emergency",
                  machine_id=case.recommended_machine_id, exam_id=case.exam_id,
                  message=f"{case.code}: routing waiting {waited:.0f} min for approval; alert repeated (level {level})",
                  payload={"case_id": case.id, "level": level})
        sent += 1
    return sent
