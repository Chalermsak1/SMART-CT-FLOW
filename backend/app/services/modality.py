"""Scanner-driven rooms (DICOM).

* Modality Worklist: what each CT console sees is the **approved** active schedule only. Proposals awaiting
  approval and Shadow Mode never reach a console.
* MPPS: once a room is switched from the simulation to its scanner, the scanner's IN PROGRESS / COMPLETED /
  DISCONTINUED reports drive the room. An IN PROGRESS step opens an active room session, which the scheduler never
  interrupts. Events are recorded at the moment they arrive on the system clock; the scanner's own times are kept as
  reported.
"""

from __future__ import annotations

from pydicom.dataset import Dataset
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core import catalog as C
from app.core.errors import Conflict, NotFound
from app.core.timeutil import ensure_utc, hospital_tz
from app.integrations.dicom import mpps as P
from app.integrations.dicom import uids
from app.integrations.dicom import worklist as W
from app.models import (
    CTMachine, EmergencyCase, ExaminationOrder, PerformedProcedureStep, QueueEntry, ScanSession, ScheduleAssignment,
    User,
)
from app.models.clinical import STARTED_STATUSES
from app.services.audit import audit
from app.services.clock import SimNow
from app.services.events import log_event
from app.services.notifications import notify
from app.services.predictions import emergency_types, predict_exam, record
from app.services.schedule import active_plan
from app.services.sessions import close_session, mark_scan_started

SOURCES = ("simulation", "modality")
WAITING = ("scheduled", "arrived", "preparing", "ready")
SPS_STATUS = {"scheduled": "SCHEDULED", "arrived": "ARRIVED", "preparing": "ARRIVED", "ready": "READY"}


def _priority(ex: ExaminationOrder) -> str:
    if ex.is_emergency or ex.priority == 1:
        return "STAT"
    return "HIGH" if ex.priority == 2 else "ROUTINE"


# --- Room switch ------------------------------------------------------------------------------------------------
def in_progress_steps(db: Session, machine_id: str) -> list[PerformedProcedureStep]:
    return db.scalars(select(PerformedProcedureStep).where(PerformedProcedureStep.machine_id == machine_id,
                                                           PerformedProcedureStep.status == P.IN_PROGRESS)).all()


def set_progress_source(db: Session, *, machine_id: str, source: str, user: User | None, now: SimNow) -> CTMachine:
    m = db.get(CTMachine, machine_id)
    if m is None:
        raise NotFound("machine not found")
    if source not in SOURCES:
        raise ValueError(f"source must be one of {SOURCES}")
    if m.progress_source == source:
        return m
    if source == "simulation" and in_progress_steps(db, m.id):
        raise Conflict(f"{m.id} has a procedure in progress on the scanner; complete or discontinue it there first")
    previous, m.progress_source = m.progress_source, source
    m.row_version += 1
    label = "its scanner (DICOM worklist + MPPS)" if source == "modality" else "the simulation"
    log_event(db, day=now.day, sim_at=now.at(now.minute), kind="machine.progress_source", category="machine",
              machine_id=m.id, message=f"{m.id} ({m.ae_title}) now driven by {label}")
    audit(db, user=user, action="machine.progress_source", entity_type="machine", entity_id=m.id,
          detail={"from": previous, "to": source})
    db.flush()
    return m


# --- Modality Worklist ------------------------------------------------------------------------------------------
def worklist_entries(db: Session, now: SimNow) -> list[W.WorklistEntry]:
    """Exams of the approved active plan that have not started, in planned order."""
    plan = active_plan(db, now.day)
    if plan is None:
        return []
    rows = db.execute(
        select(ScheduleAssignment, ExaminationOrder)
        .join(ExaminationOrder, ExaminationOrder.id == ScheduleAssignment.exam_id)
        .where(ScheduleAssignment.plan_id == plan.id, ExaminationOrder.status.in_(WAITING),
               ExaminationOrder.service_day == now.day)
        .options(selectinload(ExaminationOrder.patient))
        .order_by(ScheduleAssignment.planned_start_at, ScheduleAssignment.sequence)
    ).all()
    ae = {m.id: m.ae_title for m in db.scalars(select(CTMachine)).all()}
    queue = {q.exam_id: q for q in db.scalars(select(QueueEntry).where(QueueEntry.status == "waiting")).all()}
    tz = hospital_tz()
    out = []
    for a, ex in rows:
        q = queue.get(ex.id)
        machine = q.machine_id if q is not None else a.machine_id  # follows live lane-assist moves
        p = ex.patient
        out.append(W.WorklistEntry(
            exam_id=ex.id, accession=ex.accession, patient_id=p.pseudo_id, sex=p.sex, weight_kg=p.weight_kg,
            protocol_code=ex.protocol_code, protocol_name=C.PROTOCOLS[ex.protocol_code]["name"], contrast=ex.contrast,
            priority=_priority(ex), station_ae=ae[machine], start=ensure_utc(a.planned_start_at).astimezone(tz),
            sps_status=SPS_STATUS[ex.status]))
    return out


def worklist(db: Session, now: SimNow, query: Dataset) -> list[Dataset]:
    """C-FIND responses: matching items reduced to the requested attributes."""
    return [W.response(query, W.entry_dataset(e)) for e in worklist_entries(db, now) if W.matches(query, e)]


# --- MPPS -------------------------------------------------------------------------------------------------------
def _find_exam(db: Session, now: SimNow, step: P.PerformedStep) -> ExaminationOrder | None:
    if step.accession:
        ex = db.scalars(select(ExaminationOrder).where(ExaminationOrder.accession == step.accession)).first()
        if ex is not None and ex.service_day == now.day:
            return ex
    if step.study_uid:
        for ex in db.scalars(select(ExaminationOrder).where(ExaminationOrder.service_day == now.day)).all():
            if uids.study_uid(ex.accession) == step.study_uid:
                return ex
    return None


def _close_for_next(db: Session, sess: ScanSession, m: CTMachine, now: SimNow) -> None:
    """The scanner started another procedure, so whoever was in the room has left."""
    ex = db.get(ExaminationOrder, sess.exam_id)
    t = now.minute
    room_in = now.minutes(sess.room_in_at)
    scan_start = now.minutes(sess.scan_start_at) if sess.scan_start_at else room_in
    scan_end = now.minutes(sess.scan_end_at) if sess.scan_end_at else t
    close_session(db, ex, sess, now=now, machine_id=m.id, room_in=room_in, scan_end=scan_end, room_out=t,
                  phases={"positioning": None, "setup": None, "scan": scan_end - scan_start, "turnover": t - scan_end},
                  note=" · closed when the scanner started the next procedure")


def _start(db: Session, ex: ExaminationOrder, m: CTMachine, now: SimNow) -> None:
    t = now.minute
    if ex.arrived_at is None:
        ex.arrived_at = now.at(t)  # the scanner is the ground truth: the patient is here
    q = db.scalars(select(QueueEntry).where(QueueEntry.exam_id == ex.id)).first()
    planned = q.machine_id if q is not None else ex.assigned_machine_id
    if q is not None:
        if q.machine_id != m.id:
            ex.rerouted_count += 1
        q.machine_id, q.status = m.id, "in_progress"
    ets = emergency_types(db, [ex.id]) if ex.is_emergency else {}
    pred = predict_exam(ex, ex.patient, m.id, ets.get(ex.id))
    sess = ScanSession(exam_id=ex.id, machine_id=m.id, status="active", source="modality", room_in_at=now.at(t),
                       predicted_p50=round(pred.p50, 3), predicted_p90=round(pred.p90, 3))
    db.add(sess)
    ex.status, ex.room_in_at, ex.assigned_machine_id = "in_room", now.at(t), m.id
    record(db, exam=ex, pred=pred, sim_at=now.at(t),
           inputs={"machine": m.id, "protocol": ex.protocol_code, "contrast": ex.contrast, "source": "mpps"})
    mark_scan_started(db, ex, sess, now=now, at=t, machine_id=m.id)
    moved = f" (planned for {planned})" if planned and planned != m.id else ""
    log_event(db, day=now.day, sim_at=now.at(t), kind="dicom.mpps_in_progress", category="queue", machine_id=m.id,
              exam_id=ex.id, message=f"{ex.patient.pseudo_id} scan started on {m.id}{moved} · scanner MPPS")


def mpps_create(db: Session, ds: Dataset, sop_instance_uid: str, *, calling_ae: str, now: SimNow) -> PerformedProcedureStep:
    step = P.parse_create(ds, sop_instance_uid, calling_ae=calling_ae)
    if db.scalars(select(PerformedProcedureStep.id)
                  .where(PerformedProcedureStep.sop_instance_uid == sop_instance_uid)).first() is not None:
        raise P.MppsError(P.DUPLICATE_INSTANCE, f"MPPS {sop_instance_uid} already exists")
    m = db.scalars(select(CTMachine).where(CTMachine.ae_title == step.station_ae)).first()
    if m is None:
        raise P.MppsError(P.PROCESSING_FAILURE, f"unknown station AE title {step.station_ae}")
    if m.progress_source != "modality":
        raise P.MppsError(P.PROCESSING_FAILURE, f"{m.id} is simulated in this demo; switch it to its scanner first")
    ex = _find_exam(db, now, step)
    if ex is not None and (ex.status in STARTED_STATUSES or ex.status == "cancelled"):
        raise P.MppsError(P.PROCESSING_FAILURE, f"{ex.accession} is already {ex.status}")
    t = now.minute
    prev = db.scalars(select(ScanSession).where(ScanSession.machine_id == m.id, ScanSession.status == "active")).first()
    if prev is not None:
        _close_for_next(db, prev, m, now)
    pps = PerformedProcedureStep(
        sop_instance_uid=sop_instance_uid, status=P.IN_PROGRESS, machine_id=m.id, exam_id=ex.id if ex else None,
        station_ae=step.station_ae, calling_ae=calling_ae.strip()[:16], accession=step.accession,
        study_uid=step.study_uid, unscheduled=ex is None, started_at=now.at(t),
        reported_start=step.reported_start.isoformat() if step.reported_start else None)
    db.add(pps)
    if ex is None:
        what = f"accession {step.accession}" if step.accession else "no accession"
        notify(db, kind="dicom.unscheduled", audience="staff", severity="critical",
               title=f"Unscheduled scan on {m.id}",
               body=f"{m.id} reports a procedure with {what} that matches no order. The room is treated as busy until "
                    f"the scanner reports it ended; register or reconcile the patient.",
               dedup_key=f"dicom-unscheduled:{sop_instance_uid}", sim_at=now.at(t))
        log_event(db, day=now.day, sim_at=now.at(t), kind="dicom.mpps_unscheduled", category="queue",
                  machine_id=m.id, message=f"Unscheduled procedure started on {m.id} ({what}) · scanner MPPS")
    else:
        _start(db, ex, m, now)
    db.flush()
    return pps


def mpps_set(db: Session, sop_instance_uid: str, ds: Dataset, *, now: SimNow) -> PerformedProcedureStep:
    pps = db.scalars(select(PerformedProcedureStep)
                     .where(PerformedProcedureStep.sop_instance_uid == sop_instance_uid)).first()
    if pps is None:
        raise P.MppsError(P.NO_SUCH_INSTANCE, f"no MPPS {sop_instance_uid}")
    status, reported_end = P.parse_set(ds)
    P.check_transition(pps.status, status)
    if status is None or status == P.IN_PROGRESS:
        return pps  # attribute update (e.g. performed series) without a state change
    t = now.minute
    pps.status, pps.ended_at = status, now.at(t)
    pps.reported_end = reported_end.isoformat() if reported_end else None
    if pps.exam_id is None:
        log_event(db, day=now.day, sim_at=now.at(t), kind="dicom.mpps_unscheduled_end", category="queue",
                  machine_id=pps.machine_id, message=f"Unscheduled procedure on {pps.machine_id} {status.lower()}")
        db.flush()
        return pps
    ex = db.get(ExaminationOrder, pps.exam_id)
    sess = db.scalars(select(ScanSession).where(ScanSession.exam_id == ex.id, ScanSession.status == "active")).first()
    if sess is None:
        db.flush()
        return pps  # already closed when the scanner started the next procedure
    if status == P.COMPLETED:
        ex.status, ex.scan_end_at, sess.scan_end_at = "turnover", now.at(t), now.at(t)
        scan = t - now.minutes(sess.scan_start_at)
        log_event(db, day=now.day, sim_at=now.at(t), kind="dicom.mpps_completed", category="queue",
                  machine_id=sess.machine_id, exam_id=ex.id,
                  message=f"{ex.patient.pseudo_id} scan finished on {sess.machine_id} ({scan:.1f} min) · scanner MPPS")
    else:  # DISCONTINUED: the patient leaves unscanned; staff decide whether to rescan or cancel
        machine = sess.machine_id
        db.delete(sess)
        ex.room_in_at = ex.scan_start_at = ex.scan_end_at = None
        ex.status = "ready" if ex.ready_at else ("arrived" if ex.arrived_at else "scheduled")
        q = db.scalars(select(QueueEntry).where(QueueEntry.exam_id == ex.id)).first()
        if q is not None:
            q.status = "waiting"
        case = db.scalars(select(EmergencyCase).where(EmergencyCase.exam_id == ex.id)).first()
        if case is not None and case.status == "in_scan":
            case.status, case.actual_door_to_ct = "approved", None
        notify(db, kind="dicom.discontinued", audience="staff", severity="warning",
               title=f"Scan discontinued on {machine}",
               body=f"{ex.patient.pseudo_id} ({ex.accession}) was discontinued on the scanner and is back in the queue. "
                    f"Decide whether to rescan or cancel.",
               dedup_key=f"dicom-discontinued:{sop_instance_uid}", sim_at=now.at(t), exam_id=ex.id)
        log_event(db, day=now.day, sim_at=now.at(t), kind="dicom.mpps_discontinued", category="queue",
                  machine_id=machine, exam_id=ex.id,
                  message=f"{ex.patient.pseudo_id} scan discontinued on {machine} · scanner MPPS; back in the queue")
    db.flush()
    return pps
