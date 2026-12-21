"""Schedule versioning: propose (preview) -> approve | reject, and validated rollback.

Safety rules enforced here:
* proposals only re-time *unstarted* exams; started exams are copied as locked;
* approval requires an authorised human, a matching active version (optimistic
  concurrency, plus a row-version guard on the schedule head), and a re-check that
  no exam in the proposal has started elsewhere / no target machine went down;
* versions are immutable (see ``models.schedule``) — rollback creates a new version.
"""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.errors import Conflict, DomainError, NotFound, SafetyViolation, StaleSchedule
from app.core.timeutil import clock, to_local_iso, to_minutes, utcnow
from app.models import (
    CTMachine, EmergencyCase, ExaminationOrder, PreparationTask, QueueEntry, ScheduleApproval, ScheduleAssignment,
    ScheduleHead, SchedulePlan, TransferCase, User,
)
from app.scheduler.cpsat import Weights, optimize
from app.scheduler.emergency import RoutingAnalysis
from app.scheduler.heuristic import greedy_schedule, sequence_to_schedule
from app.scheduler.state import OpsState, build_state
from app.scheduler.types import Solution
from app.scheduler.validate import evaluate_solution, validate_solution
from app.services.audit import audit
from app.services.clock import SimNow
from app.services.events import emit, log_event
from app.services.notifications import notify

APPOINTMENT_NOTIFY_SHIFT_MIN = 10.0


def get_head(db: Session, day) -> ScheduleHead:  # noqa: ANN001
    head = db.get(ScheduleHead, day)
    if head is None:
        head = ScheduleHead(service_day=day, active_version=0, next_version=1)
        db.add(head)
        db.flush()
    return head


def active_plan(db: Session, day) -> SchedulePlan | None:  # noqa: ANN001
    head = db.get(ScheduleHead, day)
    return db.get(SchedulePlan, head.active_plan_id) if head and head.active_plan_id else None


def run_optimizer(state: OpsState, *, analysis: RoutingAnalysis | None = None, emergency_exam_id: int | None = None,
                  weights: Weights | None = None, quantile: str | None = None) -> Solution:
    s = get_settings()
    q = quantile or s.planning_quantile
    pen = analysis.penalties(emergency_exam_id) if (analysis and emergency_exam_id) else None
    sol = optimize(state.jobs, state.machines, state.now.minute, quantile=q, weights=weights,
                   time_limit=s.optimizer_time_limit_s, workers=s.optimizer_workers, window=s.optimizer_window,
                   emergency_penalty=pen, deterministic=s.optimizer_deterministic, op_end=state.op_end)
    errors = validate_solution(state.jobs, state.machines, sol, state.now.minute, quantile=q)
    if errors:
        fb = greedy_schedule(state.jobs, state.machines, state.now.minute, quantile=q)
        fb.status = "HEURISTIC_FALLBACK"
        fb.notes = [f"optimizer output rejected by validator: {errors[:3]}"]
        if validate_solution(state.jobs, state.machines, fb, state.now.minute, quantile=q):
            raise DomainError("No valid schedule could be produced", details={"errors": errors[:10]})
        sol = fb
    return sol


def _content_hash(rows: list[tuple]) -> str:
    return hashlib.sha256(json.dumps(sorted(rows), default=str).encode()).hexdigest()


def create_plan(db: Session, *, state: OpsState, sol: Solution, kind: str, reason: str, user: User | None,
                emergency_case_id: int | None = None, rollback_of: int | None = None,
                override: dict | None = None) -> SchedulePlan:
    now = state.now
    head = get_head(db, now.day)
    version = head.next_version
    head.next_version = version + 1
    parent_id = head.active_plan_id
    queue = {q.exam_id: q for q in db.scalars(select(QueueEntry)).all()}
    jobs = {j.exam_id: j for j in state.jobs}

    rows: list[dict] = []
    for lk in state.locked:
        ex = state.exams[lk["exam_id"]]
        end = lk["room_out"] if lk["room_out"] is not None else lk["room_in"] + (ex.est_p50 or 10.0)
        ms = state.machines.get(lk["machine_id"])
        if lk["room_out"] is None and ms is not None and ms.active_exam_id == ex.id:
            # The active exam ends when the planner expects its room to be free (from its current phase), the same
            # estimate the next patient is placed after: a proposal never shows anyone starting inside it.
            end = ms.available_at
        rows.append(dict(exam_id=ex.id, machine_id=lk["machine_id"], start=lk["room_in"], end=end,
                         room=ex.est_p80 or (end - lk["room_in"]), p50=ex.est_p50 or (end - lk["room_in"]),
                         p90=ex.est_p90 or (end - lk["room_in"]), locked=True, emergency=ex.is_emergency,
                         moved=False, shift=None))
    affected, added = [], []
    for p in sol.placements:
        j = jobs[p.exam_id]
        q = queue.get(p.exam_id)
        ref = None
        if q is not None and q.status == "waiting":
            ref_dt = q.projected_start_at or q.planned_start_at
            ref = now.minutes(ref_dt) if ref_dt else None
        moved = bool(q is not None and q.status == "waiting" and q.machine_id != p.machine_id)
        shift = (p.start - ref) if ref is not None else None
        rows.append(dict(exam_id=p.exam_id, machine_id=p.machine_id, start=p.start, end=p.end, room=p.end - p.start,
                         p50=p.p50, p90=p.p90, locked=False, emergency=j.is_emergency, moved=moved, shift=shift))
        if q is None or q.status != "waiting":
            added.append({"exam_id": p.exam_id, "label": j.label, "machine_id": p.machine_id,
                          "start": clock(p.start), "is_emergency": j.is_emergency})
        elif moved or (shift is not None and abs(shift) >= 1.0):
            affected.append({"exam_id": p.exam_id, "label": j.label, "priority": j.priority,
                             "from_machine": q.machine_id, "to_machine": p.machine_id,
                             "old_start": clock(ref) if ref is not None else None, "new_start": clock(p.start),
                             "shift_min": round(shift, 1) if shift is not None else None, "moved_machine": moved})
    delays = [a["shift_min"] for a in affected if a["shift_min"] is not None and a["shift_min"] > 0]
    changes = {
        "affected_count": len(affected),
        "delayed_count": len(delays),
        "earlier_count": sum(1 for a in affected if a["shift_min"] is not None and a["shift_min"] < 0),
        "moved_count": sum(1 for a in affected if a["moved_machine"]),
        "avg_delay_min": round(sum(delays) / len(delays), 2) if delays else 0.0,
        "max_delay_min": round(max(delays), 2) if delays else 0.0,
        "total_delay_patient_min": round(sum(delays), 1),
        "affected": sorted(affected, key=lambda a: -(a["shift_min"] or 0))[:60],
        "added": added,
    }
    metrics = evaluate_solution(state.jobs, state.machines, sol, now.minute, op_end=state.op_end)
    by_machine: dict[str, list[dict]] = {}
    for r in rows:
        by_machine.setdefault(r["machine_id"], []).append(r)
    for mrows in by_machine.values():
        mrows.sort(key=lambda r: (not r["locked"], r["start"]))
        for i, r in enumerate(mrows):
            r["sequence"] = i
    plan = SchedulePlan(
        service_day=now.day, version=version, parent_plan_id=parent_id, based_on_version=head.active_version,
        rollback_of_plan_id=rollback_of, kind=kind, status="proposed", reason=reason[:300],
        emergency_case_id=emergency_case_id, created_by=user.id if user else None, sim_at=now.utc,
        solver={"status": sol.status, "solve_ms": sol.solve_ms, "window": sol.window_size, "notes": sol.notes[:10],
                "objective": sol.objective, "quantile": get_settings().planning_quantile}
               | ({"override": override} if override else {}),  # staff forced a room other than the software pick
        metrics=metrics, changes=changes,
        content_hash=_content_hash([(r["exam_id"], r["machine_id"], r["sequence"], round(r["start"], 1)) for r in rows]),
    )
    db.add(plan)
    db.flush()
    for r in rows:
        db.add(ScheduleAssignment(
            plan_id=plan.id, exam_id=r["exam_id"], machine_id=r["machine_id"], sequence=r["sequence"],
            planned_start_at=now.at(r["start"]), planned_end_at=now.at(max(r["end"], r["start"])),
            planned_room_min=round(r["room"], 3), p50=round(r["p50"], 3), p90=round(r["p90"], 3), locked=r["locked"],
            is_emergency=r["emergency"], moved_machine=r["moved"],
            shift_min=round(r["shift"], 2) if r["shift"] is not None else None))
    db.flush()
    log_event(db, day=now.day, sim_at=now.utc, kind="schedule.proposed", category="schedule",
              message=f"Schedule v{version} proposed ({kind}): {reason[:120]} — {changes['affected_count']} patients re-timed",
              payload={"plan_id": plan.id, "version": version})
    emit(db, {"type": "schedule.proposed", "data": plan_summary(plan)})
    return plan


def plan_summary(plan: SchedulePlan) -> dict:
    return {
        "id": plan.id, "version": plan.version, "kind": plan.kind, "status": plan.status, "reason": plan.reason,
        "service_day": plan.service_day.isoformat(), "based_on_version": plan.based_on_version,
        "parent_plan_id": plan.parent_plan_id, "rollback_of_plan_id": plan.rollback_of_plan_id,
        "emergency_case_id": plan.emergency_case_id, "created_at": to_local_iso(plan.created_at),
        "sim_at": to_local_iso(plan.sim_at), "decided_at": to_local_iso(plan.decided_at),
        "content_hash": plan.content_hash, "solver": plan.solver,
        "changes": {k: v for k, v in plan.changes.items() if k not in ("affected", "added")},
        "metrics": plan.metrics,
    }


def plan_detail(db: Session, plan: SchedulePlan) -> dict:
    exams = {e.id: e for e in db.scalars(select(ExaminationOrder).where(
        ExaminationOrder.id.in_([a.exam_id for a in plan.assignments])).options(selectinload(ExaminationOrder.patient))).all()}
    out = plan_summary(plan)
    out["changes"] = plan.changes
    out["assignments"] = [{
        "exam_id": a.exam_id, "accession": exams[a.exam_id].accession, "pseudo_id": exams[a.exam_id].patient.pseudo_id,
        "protocol": exams[a.exam_id].protocol_code, "contrast": exams[a.exam_id].contrast,
        "priority": exams[a.exam_id].priority, "machine_id": a.machine_id, "sequence": a.sequence,
        "planned_start": to_local_iso(a.planned_start_at), "planned_end": to_local_iso(a.planned_end_at),
        "start_min": round(to_minutes(plan.service_day, a.planned_start_at), 2),
        "end_min": round(to_minutes(plan.service_day, a.planned_end_at), 2),
        "planned_room_min": a.planned_room_min, "p50": a.p50, "p90": a.p90, "locked": a.locked,
        "is_emergency": a.is_emergency, "moved_machine": a.moved_machine, "shift_min": a.shift_min,
    } for a in sorted(plan.assignments, key=lambda a: (a.machine_id, a.sequence))]
    out["approvals"] = [{"decision": ap.decision, "decided_by": ap.decided_by, "role": ap.decided_role,
                         "decided_at": to_local_iso(ap.decided_at), "comment": ap.comment,
                         "expected_version": ap.expected_version} for ap in plan.approvals]
    return out


def apply_plan_to_queue(db: Session, plan: SchedulePlan) -> None:
    entries = {q.exam_id: q for q in db.scalars(select(QueueEntry)).all()}
    in_plan = set()
    for a in plan.assignments:
        in_plan.add(a.exam_id)
        if a.locked:
            continue
        ex = db.get(ExaminationOrder, a.exam_id)
        if ex is None or ex.room_in_at is not None or ex.status == "cancelled":
            continue
        q = entries.get(a.exam_id)
        if q is None:
            q = QueueEntry(exam_id=a.exam_id, machine_id=a.machine_id, position=a.sequence)
            db.add(q)
        q.machine_id, q.position, q.plan_id, q.status = a.machine_id, a.sequence, plan.id, "waiting"
        q.planned_start_at, q.planned_end_at = a.planned_start_at, a.planned_end_at
        q.projected_start_at, q.projected_end_at = a.planned_start_at, a.planned_end_at
        q.lane_assist = False
        ex.assigned_machine_id = a.machine_id
    for exam_id, q in entries.items():
        if exam_id not in in_plan and q.status == "waiting":
            q.status = "removed"


def approve(db: Session, *, plan_id: int, user: User, expected_version: int | None, comment: str | None,
            now: SimNow, idem_key: str | None = None, decision: str = "approved") -> SchedulePlan:
    plan = db.get(SchedulePlan, plan_id)
    if plan is None:
        raise NotFound(f"schedule plan {plan_id} not found")
    if plan.status != "proposed":
        raise Conflict(f"schedule v{plan.version} is already {plan.status}", details={"status": plan.status})
    head = get_head(db, plan.service_day)
    if expected_version is not None and expected_version != head.active_version:
        raise StaleSchedule(f"active schedule is v{head.active_version}; you approved against v{expected_version}",
                            details={"active_version": head.active_version, "expected_version": expected_version})
    if plan.based_on_version != head.active_version:
        raise StaleSchedule(
            f"proposal v{plan.version} was computed against v{plan.based_on_version} but v{head.active_version} is now "
            "active; request a new preview", details={"active_version": head.active_version})
    for a in plan.assignments:
        if a.locked:
            continue
        ex = db.get(ExaminationOrder, a.exam_id)
        if ex is None or ex.status == "cancelled":
            continue
        if ex.room_in_at is not None and ex.assigned_machine_id != a.machine_id:
            raise StaleSchedule(f"{ex.accession} started on {ex.assigned_machine_id} after this preview; re-preview required")
        m = db.get(CTMachine, a.machine_id)
        if a.is_emergency and m is not None and m.status != "available":
            raise SafetyViolation(f"{a.machine_id} is {m.status}; the emergency cannot be routed there — re-preview")
    prev = db.get(SchedulePlan, head.active_plan_id) if head.active_plan_id else None
    ts = utcnow()
    if prev is not None:
        prev.status, prev.decided_at = "superseded", prev.decided_at or ts
    plan.status, plan.decided_at = "active", ts
    old_version = head.active_version
    head.active_plan_id, head.active_version = plan.id, plan.version
    expired_emergency_cases: list[int] = []
    for other in db.scalars(select(SchedulePlan).where(SchedulePlan.service_day == plan.service_day,
                                                       SchedulePlan.status == "proposed",
                                                       SchedulePlan.id != plan.id)).all():
        if other.based_on_version == old_version:
            other.status = "expired"
            if other.emergency_case_id and other.emergency_case_id != plan.emergency_case_id:
                expired_emergency_cases.append(other.emergency_case_id)
    db.flush()  # raises StaleDataError if another approval committed first (row_version on the head)
    db.add(ScheduleApproval(plan_id=plan.id, decision=decision, decided_by=user.id, decided_role=user.role,
                            sim_at=now.utc, expected_version=expected_version, comment=comment,
                            idempotency_key=idem_key, waited_min=_waited(db, plan, now)))
    # Notify patients whose appointment moved (before the queue is rewritten).
    old_queue = {q.exam_id: q for q in db.scalars(select(QueueEntry)).all()}
    apply_plan_to_queue(db, plan)
    for a in plan.assignments:
        if a.locked or a.shift_min is None or abs(a.shift_min) < APPOINTMENT_NOTIFY_SHIFT_MIN:
            continue
        ex = db.get(ExaminationOrder, a.exam_id)
        if ex is None or ex.is_emergency or ex.category not in ("OPD", "IPD"):
            continue
        direction = "earlier" if a.shift_min < 0 else "later"
        notify(db, kind="appointment.changed", audience="opd" if ex.category == "OPD" else "ipd",
               severity="info" if a.shift_min < 0 else "warning",
               title=f"{ex.patient.pseudo_id}: CT {direction} by {abs(a.shift_min):.0f} min",
               body=(f"New expected room-in {clock(now.minutes(a.planned_start_at))} on {a.machine_id} "
                     f"(schedule v{plan.version}). " + ("Please come earlier if possible." if a.shift_min < 0 else
                                                        "Sorry for the delay — we will keep you updated.")),
               dedup_key=f"appt:{ex.id}", window_min=60, sim_at=now.utc, exam_id=ex.id, patient_id=ex.patient_id,
               payload={"shift_min": a.shift_min, "machine_id": a.machine_id, "version": plan.version})
        q_old = old_queue.get(ex.id)
        if ex.category == "OPD" and ex.status == "scheduled" and ex.expected_arrival_at is not None and q_old is not None:
            from datetime import timedelta
            ex.expected_arrival_at = ex.expected_arrival_at + timedelta(minutes=a.shift_min)
    if plan.emergency_case_id:
        case = db.get(EmergencyCase, plan.emergency_case_id)
        if case is not None:
            case.status, case.approved_plan_id, case.awaiting_since = "approved", plan.id, None
            ex = db.get(ExaminationOrder, case.exam_id)
            a = next((x for x in plan.assignments if x.exam_id == case.exam_id), None)
            if ex is not None and a is not None and ex.status == "pending_approval":
                spec_m = db.get(CTMachine, a.machine_id)
                task = next((t for t in ex.prep_tasks if t.kind == "ed_transport"), None)
                if task is not None:
                    task.est_min = spec_m.transport_from_ed_min if spec_m else task.est_min
                if ex.arrived_at is None:
                    ex.status = "scheduled"  # pre-alert approved before arrival: the room is held for the patient
                else:
                    ex.status = "arrived"
                    readiness_left = any(t.required and t.kind != "ed_transport" and t.status in ("pending", "in_progress")
                                         for t in ex.prep_tasks)
                    if task is not None and not readiness_left:  # otherwise transport follows the readiness work
                        task.status, task.started_at = "in_progress", max(now.utc, case.door_at)
                from app.services.emergency import brief_team

                brief_team(db, case, a.machine_id, now)
    if plan.kind == "transfer":
        for tr in db.scalars(select(TransferCase).where(TransferCase.exam_id.in_([a.exam_id for a in plan.assignments]))).all():
            if tr.status not in ("scanned", "cancelled"):
                tr.buffer_reserved = True
    word = "rolled back to" if decision == "rolled_back" else "approved"
    notify(db, kind="schedule.approved", audience="staff", severity="info",
           title=f"Schedule v{plan.version} {word} ({plan.kind})",
           body=f"{user.full_name} ({user.role}) {word} v{plan.version}: {plan.reason[:140]}. "
                f"{plan.changes.get('affected_count', 0)} patients re-timed.",
           dedup_key=f"schedule:{plan.id}:{decision}", sim_at=now.utc, payload={"plan_id": plan.id})
    log_event(db, day=now.day, sim_at=now.utc, kind=f"schedule.{decision}", category="schedule",
              message=f"{user.full_name} ({user.role.replace('_', ' ')}) {word} schedule v{plan.version} ({plan.kind})",
              payload={"plan_id": plan.id, "version": plan.version})
    audit(db, user=user, action=f"schedule.{decision}", entity_type="schedule_plan", entity_id=plan.id,
          detail={"version": plan.version, "expected_version": expected_version, "kind": plan.kind,
                  "affected": plan.changes.get("affected_count")}, idempotency_key=idem_key)
    emit(db, {"type": f"schedule.{decision}", "data": plan_summary(plan)})
    db.flush()
    _repropose_expired_emergencies(db, expired_emergency_cases, plan, now)
    _cover_unqueued_exams(db, plan, now)
    return plan


def _cover_unqueued_exams(db: Session, approved: SchedulePlan, now: SimNow) -> None:
    """Exams created after the approved version was computed (e.g. an accepted transfer whose own proposal was
    just expired) are in no queue. Propose a covering re-plan so they cannot be silently forgotten."""
    from app.scheduler.state import UNSTARTED

    queued = {q.exam_id for q in db.scalars(select(QueueEntry).where(QueueEntry.status.in_(("waiting", "in_progress")))).all()}
    orphans = db.scalars(select(ExaminationOrder).where(
        ExaminationOrder.service_day == approved.service_day, ExaminationOrder.status.in_(UNSTARTED),
        ExaminationOrder.room_in_at.is_(None))).all()
    orphans = [e for e in orphans if e.id not in queued]
    if not orphans:
        return
    # A proposal already pending on the new version (e.g. a re-proposed emergency) re-plans every unstarted exam.
    covered = set(db.scalars(select(ScheduleAssignment.exam_id).join(SchedulePlan, ScheduleAssignment.plan_id == SchedulePlan.id)
                             .where(SchedulePlan.status == "proposed", SchedulePlan.based_on_version == approved.version)).all())
    orphans = [e for e in orphans if e.id not in covered]
    if not orphans:
        return
    labels = ", ".join(e.accession for e in orphans[:5]) + ("…" if len(orphans) > 5 else "")
    try:
        propose(db, user=None, now=now, kind="reoptimize",
                reason=f"{len(orphans)} patient(s) not covered by v{approved.version} ({labels}) — re-plan required")
    except DomainError as exc:
        notify(db, kind="schedule.unqueued", audience="staff", severity="warning",
               title=f"{len(orphans)} patient(s) are not in the active schedule",
               body=f"{labels} were created after v{approved.version} was computed and automatic re-planning failed: {exc}",
               dedup_key=f"unqueued:{approved.id}", sim_at=now.utc)


def _repropose_expired_emergencies(db: Session, case_ids: list[int], approved: SchedulePlan, now: SimNow) -> None:
    """An emergency whose routing proposal was invalidated by this approval must not drop out of sight: it is
    not part of the approved schedule (its exam waits in `pending_approval`). Re-run its routing on the new
    active schedule — the fresh proposal still requires human approval."""
    if not case_ids:
        return
    from app.services import emergency as E  # local import: emergency imports this module

    for cid in case_ids:
        case = db.get(EmergencyCase, cid)
        if case is None or case.status != "proposed":
            continue
        try:
            E.preview(db, case=case, user=None, now=now)
            log_event(db, day=now.day, sim_at=now.utc, kind="emergency.reproposed", category="emergency",
                      exam_id=case.exam_id,
                      message=f"{case.code}: proposal invalidated by schedule v{approved.version} — routing re-proposed "
                              f"on the new schedule (approval required)", payload={"case_id": case.id})
        except DomainError as exc:  # keep the case visible even if re-routing fails right now
            notify(db, kind="emergency.reproposal_failed", audience="staff", severity="critical",
                   title=f"{case.code}: routing must be re-previewed",
                   body=f"The proposal was invalidated by schedule v{approved.version} and automatic re-routing failed: "
                        f"{exc}. Re-preview the emergency now.",
                   dedup_key=f"em-repropose-failed:{case.id}", sim_at=now.utc, exam_id=case.exam_id)
    db.flush()


def _waited(db: Session, plan: SchedulePlan, now: SimNow) -> float | None:
    """How long the emergency routing this plan proposes has waited for a decision (department minutes), or None."""
    case = db.get(EmergencyCase, plan.emergency_case_id) if plan.emergency_case_id else None
    if case is None or case.status != "proposed" or case.awaiting_since is None:
        return None
    return round(now.minute - now.minutes(case.awaiting_since), 2)


def reject(db: Session, *, plan_id: int, user: User, reason: str, now: SimNow, idem_key: str | None = None) -> SchedulePlan:
    plan = db.get(SchedulePlan, plan_id)
    if plan is None:
        raise NotFound(f"schedule plan {plan_id} not found")
    if plan.status != "proposed":
        raise Conflict(f"schedule v{plan.version} is already {plan.status}")
    plan.status, plan.decided_at = "rejected", utcnow()
    db.add(ScheduleApproval(plan_id=plan.id, decision="rejected", decided_by=user.id, decided_role=user.role,
                            sim_at=now.utc, comment=reason, idempotency_key=idem_key, waited_min=_waited(db, plan, now)))
    if plan.emergency_case_id:
        case = db.get(EmergencyCase, plan.emergency_case_id)
        if case is not None and case.status == "proposed":
            case.status, case.awaiting_since = "rejected", None
            notify(db, kind="emergency.routing_rejected", audience="er", severity="critical",
                   title=f"{case.code}: routing proposal rejected",
                   body=f"{user.full_name} rejected v{plan.version}: {reason}. A new routing decision is required.",
                   dedup_key=f"em-reject:{case.id}:{plan.id}", sim_at=now.utc, exam_id=case.exam_id)
    log_event(db, day=now.day, sim_at=now.utc, kind="schedule.rejected", category="schedule",
              message=f"{user.full_name} rejected schedule v{plan.version}: {reason[:120]}", payload={"plan_id": plan.id})
    audit(db, user=user, action="schedule.rejected", entity_type="schedule_plan", entity_id=plan.id,
          detail={"version": plan.version, "reason": reason}, idempotency_key=idem_key)
    emit(db, {"type": "schedule.rejected", "data": plan_summary(plan)})
    db.flush()
    return plan


def propose(db: Session, *, user: User | None, now: SimNow, kind: str, reason: str, weights: Weights | None = None,
            quantile: str | None = None) -> SchedulePlan:
    state = build_state(db, now)
    if not state.jobs:
        raise Conflict("there are no unstarted examinations to schedule")
    sol = run_optimizer(state, weights=weights, quantile=quantile)
    plan = create_plan(db, state=state, sol=sol, kind=kind, reason=reason, user=user)
    if user is not None:
        audit(db, user=user, action="schedule.proposed", entity_type="schedule_plan", entity_id=plan.id,
              detail={"kind": kind, "version": plan.version})
    return plan


def rollback(db: Session, *, target_plan_id: int, user: User, expected_version: int | None, reason: str,
             now: SimNow, idem_key: str | None = None) -> SchedulePlan:
    target = db.get(SchedulePlan, target_plan_id)
    if target is None:
        raise NotFound(f"schedule plan {target_plan_id} not found")
    head = get_head(db, target.service_day)
    if target.status != "superseded":
        raise Conflict(f"only previously active (superseded) versions can be restored; v{target.version} is {target.status}")
    if expected_version is not None and expected_version != head.active_version:
        raise StaleSchedule(f"active schedule is v{head.active_version}; you requested rollback against v{expected_version}")
    state = build_state(db, now)
    target_map = {a.exam_id: a for a in target.assignments}
    blocking = [j for j in state.jobs if j.is_emergency and j.exam_id not in target_map]
    if blocking:
        raise Conflict("rollback would unschedule emergencies that are still waiting: "
                       + ", ".join(j.label for j in blocking) + ". Route or cancel them first.",
                       details={"blocking_exam_ids": [j.exam_id for j in blocking]})
    order: dict[str, list] = {m: [] for m in state.machines}
    extra = []
    for j in state.jobs:
        a = target_map.get(j.exam_id)
        if a is not None and not a.locked and a.machine_id in j.durations and a.machine_id in state.machines \
                and not state.machines[a.machine_id].down_windows:
            order[a.machine_id].append((a.sequence, j))
        else:
            extra.append(j)
    seq = {m: [j for _, j in sorted(v, key=lambda t: t[0])] for m, v in order.items()}
    sol = sequence_to_schedule(seq, state.machines, now.minute, quantile=get_settings().planning_quantile)
    if extra:
        start_state = {}
        offsets = {}
        for m in state.machines:
            mp = sol.machine_sequence(m)
            if mp:
                lj = next(j for j in state.jobs if j.exam_id == mp[-1].exam_id)
                start_state[m] = (mp[-1].end, lj.protocol, lj.contrast)
            offsets[m] = len(mp)
        tail = greedy_schedule(extra, state.machines, now.minute, ordered=False, start_state=start_state, seq_offset=offsets)
        sol.placements += tail.placements
    sol.status = "ROLLBACK_SEQUENCE"
    errors = validate_solution(state.jobs, state.machines, sol, now.minute)
    if errors:
        raise SafetyViolation("restored schedule is no longer valid", details={"errors": errors[:10]})
    plan = create_plan(db, state=state, sol=sol, kind="rollback", reason=f"Rollback to v{target.version}: {reason}",
                       user=user, rollback_of=target.id)
    return approve(db, plan_id=plan.id, user=user, expected_version=head.active_version, comment=reason, now=now,
                   idem_key=idem_key, decision="rolled_back")


def prep_task_for(exam: ExaminationOrder, kind: str) -> PreparationTask | None:
    return next((t for t in exam.prep_tasks if t.kind == kind), None)
