"""Build the scheduler's view (machines + unstarted jobs) from the operational database.

Only predictions and observed timestamps are used — never simulator ground truth.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.ai.duration import registry
from app.core import catalog as C
from app.models import (
    CTMachine, EmergencyCase, ExaminationOrder, PerformedProcedureStep, QueueEntry, ScanSession, TransferCase,
)
from app.scheduler.emergency import emergency_ready_at
from app.scheduler.types import Job, JobDuration, MachineState
from app.services.clock import SimNow
from app.services.predictions import emergency_types, predict_exam

UNSTARTED = ("scheduled", "arrived", "preparing", "ready")
DEFAULT_DOWN_MIN = 120.0


@dataclass
class OpsState:
    now: SimNow
    machines: dict[str, MachineState]
    jobs: list[Job]
    exams: dict[int, ExaminationOrder] = field(default_factory=dict)
    locked: list[dict] = field(default_factory=list)
    specs: dict[str, C.MachineSpec] = field(default_factory=dict)
    # The department's opening hours (settings): work after closing counts as overtime for the planner.
    op_start: float = float(C.OPERATING_START_MIN)
    op_end: float = float(C.OPERATING_END_MIN)


def machine_specs(db: Session) -> dict[str, C.MachineSpec]:
    specs = {}
    for m in db.scalars(select(CTMachine).options(selectinload(CTMachine.capabilities))).all():
        caps = {c.protocol_code: C.Capability(c.supported, c.contrast_supported, c.setup_extra_min, c.preferred)
                for c in m.capabilities}
        specs[m.id] = C.MachineSpec(id=m.id, lane=m.lane, speed_factor=m.speed_factor, icu_capable=m.icu_capable,
                                    max_weight_kg=m.max_weight_kg, injector_prime_min=m.injector_prime_min,
                                    transport_from_ed_min=m.transport_from_ed_min, staff_ready=m.staff_ready,
                                    capabilities=caps)
    registry.set_rooms(specs)
    return specs


def remaining_session(exam: ExaminationOrder, now: SimNow, et: str | None, machine_id: str) -> tuple[float, float, float]:
    """(remaining scan P50, remaining total P50, remaining total P90) for an active session, from predictions."""
    pred = predict_exam(exam, exam.patient, machine_id, et)
    ph = pred.phases
    pre50, pre90 = ph.get("pre_scan", {}).get("p50", 0), ph.get("pre_scan", {}).get("p90", 0)
    sc50, sc90 = ph.get("scan", {}).get("p50", 0), ph.get("scan", {}).get("p90", 0)
    tu50, tu90 = ph.get("turnover", {}).get("p50", 0), ph.get("turnover", {}).get("p90", 0)
    t = now.minute
    if exam.status == "in_room":
        e = t - now.minutes(exam.room_in_at)
        return sc50, max(0.3, pre50 - e) + sc50 + tu50, max(0.5, pre90 - e) + sc90 + tu90
    if exam.status == "scanning":
        e = t - now.minutes(exam.scan_start_at)
        rs = max(0.2, sc50 - e)
        return rs, rs + tu50, max(0.4, sc90 - e) + tu90
    if exam.status == "turnover":
        e = t - now.minutes(exam.scan_end_at)
        return 0.0, max(0.2, tu50 - e), max(0.4, tu90 - e)
    return 0.0, 0.0, 0.0


def predicted_release(exam: ExaminationOrder, now: SimNow, transfer: TransferCase | None) -> float:
    t = now.minute
    if exam.status == "ready":
        return t
    pending = [k for k in exam.prep_tasks if k.required and k.status in ("pending", "in_progress")]
    remaining = 0.0
    for task in pending:
        if task.status == "in_progress" and task.started_at is not None:
            remaining += max(0.5, task.est_min - (t - now.minutes(task.started_at)))
        else:
            remaining += task.est_min
        if task.uses_bay:
            remaining += C.BAY_OVERHEAD_MIN
    if exam.status in ("arrived", "preparing"):
        return t + remaining
    if transfer is not None:
        if transfer.predicted_ct_ready_at is not None:
            return max(t, now.minutes(transfer.predicted_ct_ready_at))
        return t + 60.0
    arrival = now.minutes(exam.expected_arrival_at) if exam.expected_arrival_at else t
    return max(t, arrival + remaining)


def ed_readiness_min(exam: ExaminationOrder, now: SimNow) -> float:
    """Minutes of CT-readiness work an emergency still needs in the ED before transport (done one after another)."""
    left = 0.0
    for task in exam.prep_tasks:
        if not task.required or task.kind == "ed_transport" or task.status not in ("pending", "in_progress"):
            continue
        if task.status == "in_progress" and task.started_at is not None:
            left += max(0.5, task.est_min - (now.minute - now.minutes(task.started_at)))
        else:
            left += task.est_min
    return left


def build_state(db: Session, now: SimNow, *, include_exam_ids: set[int] | None = None,
                exclude_exam_ids: set[int] | None = None, specs: dict[str, C.MachineSpec] | None = None) -> OpsState:
    include_exam_ids = include_exam_ids or set()
    exclude_exam_ids = exclude_exam_ids or set()
    specs = specs or machine_specs(db)
    t = now.minute
    exams = db.scalars(
        select(ExaminationOrder)
        .where(ExaminationOrder.service_day == now.day)
        .options(selectinload(ExaminationOrder.patient), selectinload(ExaminationOrder.prep_tasks))
    ).all()
    by_id = {e.id: e for e in exams}
    ets = emergency_types(db, [e.id for e in exams if e.is_emergency])
    em_cases = {c.exam_id: c for c in db.scalars(select(EmergencyCase).where(EmergencyCase.exam_id.in_(list(ets)))).all()} if ets else {}
    transfers = {tr.exam_id: tr for tr in db.scalars(select(TransferCase).where(TransferCase.exam_id.is_not(None))).all()}
    queue = {q.exam_id: q for q in db.scalars(select(QueueEntry)).all()}

    machines: dict[str, MachineState] = {}
    active_sessions = {s.machine_id: s for s in db.scalars(select(ScanSession).where(ScanSession.status == "active")).all()}
    unscheduled = {p.machine_id: p for p in db.scalars(select(PerformedProcedureStep).where(
        PerformedProcedureStep.status == "IN PROGRESS", PerformedProcedureStep.unscheduled.is_(True),
        PerformedProcedureStep.released_at.is_(None))).all()}
    last_done: dict[str, ExaminationOrder] = {}
    for e in exams:
        if e.room_out_at is not None and e.assigned_machine_id:
            prev = last_done.get(e.assigned_machine_id)
            if prev is None or e.room_out_at > prev.room_out_at:
                last_done[e.assigned_machine_id] = e
    for mid, spec in specs.items():
        row = db.get(CTMachine, mid)
        ms = MachineState(spec=spec, available_at=t, available_p90=t)
        sess = active_sessions.get(mid)
        if sess is not None and sess.exam_id in by_id:
            ex = by_id[sess.exam_id]
            rs, r50, r90 = remaining_session(ex, now, ets.get(ex.id), mid)
            ms.available_at, ms.available_p90 = t + r50, t + r90
            ms.active_exam_id, ms.active_phase = ex.id, ex.status
            ms.active_label = f"{ex.patient.pseudo_id} · {ex.protocol_code}{' +C' if ex.contrast else ''}"
            ms.remaining_scan_p50, ms.remaining_total_p50, ms.remaining_total_p90 = rs, r50, r90
            ms.last_protocol, ms.last_contrast = ex.protocol_code, ex.contrast
        elif mid in last_done:
            ms.last_protocol, ms.last_contrast = last_done[mid].protocol_code, last_done[mid].contrast
        pps = unscheduled.get(mid)
        if pps is not None:  # the scanner reports a procedure with no matching order: the room is busy
            elapsed = t - now.minutes(pps.started_at)
            ms.available_at = max(ms.available_at, t + max(1.0, C.UNSCHEDULED_PROCEDURE[0] - elapsed))
            ms.available_p90 = max(ms.available_p90, t + max(2.0, C.UNSCHEDULED_PROCEDURE[1] - elapsed))
            ms.active_label = ms.active_label or "Unscheduled procedure (scanner)"
        if row is not None and row.status in ("down", "maintenance"):
            start = max(t, ms.available_at)
            if row.down_since is not None:
                start = max(start, now.minutes(row.down_since))
            end = now.minutes(row.down_until) if row.down_until is not None else t + DEFAULT_DOWN_MIN
            if end > start:
                ms.down_windows.append((start, end))
        machines[mid] = ms

    jobs: list[Job] = []
    locked: list[dict] = []
    for e in exams:
        if e.id in exclude_exam_ids or e.status == "cancelled":
            continue
        if e.room_in_at is not None:
            locked.append({"exam_id": e.id, "machine_id": e.assigned_machine_id, "room_in": now.minutes(e.room_in_at),
                           "room_out": now.minutes(e.room_out_at) if e.room_out_at else None, "status": e.status})
            continue
        if e.status not in UNSTARTED and not (e.status == "pending_approval" and e.id in include_exam_ids):
            continue
        if e.status == "pending_approval" and e.id not in include_exam_ids:
            continue
        p = e.patient
        et = ets.get(e.id)
        durs: dict[str, JobDuration] = {}
        for mid, spec in specs.items():
            ok, _ = C.compatibility(spec, protocol=e.protocol_code, contrast=e.contrast, category=p.category,
                                    mobility=p.mobility, weight_kg=C.planning_weight(p.weight_kg))
            if not ok:
                continue
            pred = predict_exam(e, p, mid, et)
            durs[mid] = JobDuration(pred.p50, pred.p80, pred.p90, pred.phases.get("pre_scan", {}).get("p50", 0.0))
        if not durs:
            continue
        q = queue.get(e.id)
        prior_start = None
        if q is not None and q.status == "waiting":
            ref = q.projected_start_at or q.planned_start_at
            prior_start = now.minutes(ref) if ref else None
        job = Job(exam_id=e.id, label=p.pseudo_id, protocol=e.protocol_code, contrast=e.contrast, priority=e.priority,
                  category=p.category, mobility=p.mobility, isolation=p.isolation, weight_kg=C.planning_weight(p.weight_kg),
                  release=predicted_release(e, now, transfers.get(e.id)), durations=durs,
                  preferred_machine=C.lane_machine(e.preferred_lane),
                  lane_rooms=C.lane_rooms(specs, e.preferred_lane), is_emergency=e.is_emergency,
                  prior_machine=q.machine_id if q is not None and q.status == "waiting" else None,
                  prior_start=prior_start, prior_sequence=q.position if q is not None else None,
                  max_wait=C.MAX_WAIT_MIN.get(e.priority, 120.0))
        if e.is_emergency:
            case = em_cases.get(e.id)
            door = now.minutes(case.door_at) if case else t
            job.door_at = door
            if e.status == "ready":
                job.release_by_machine = {m: t for m in durs}
            else:
                job.ed_prep_min = ed_readiness_min(e, now)
                job.release_by_machine = {
                    m: emergency_ready_at(now=t, door=door, ed_prep_min=job.ed_prep_min, spec=specs[m]) for m in durs}
            job.release = min(job.release_by_machine.values())
            job.prior_machine = job.prior_start = None
        jobs.append(job)
    from app.services import department as D

    hours = D.get(db)
    return OpsState(now=now, machines=machines, jobs=jobs, exams=by_id, locked=locked, specs=specs,
                    op_start=hours.opening_min, op_end=hours.closing_min)
