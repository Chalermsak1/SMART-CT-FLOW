"""Room-session transitions shared by the simulation engine and scanner (DICOM MPPS) reports."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EmergencyCase, ExaminationOrder, QueueEntry, ScanSession, TransferCase
from app.services.clock import SimNow
from app.services.events import log_event
from app.services.predictions import close_actual


def _r(v: float | None) -> float | None:
    return None if v is None else round(v, 3)


def mark_scan_started(db: Session, ex: ExaminationOrder, sess: ScanSession, *, now: SimNow, at: float,
                      machine_id: str) -> None:
    ex.status, ex.scan_start_at, sess.scan_start_at = "scanning", now.at(at), now.at(at)
    if ex.is_emergency:
        case = db.scalars(select(EmergencyCase).where(EmergencyCase.exam_id == ex.id)).first()
        if case is not None:
            case.status = "in_scan"
            case.actual_door_to_ct = round(at - now.minutes(case.door_at), 2)
            log_event(db, day=now.day, sim_at=now.at(at), kind="emergency.scan_started", category="emergency",
                      machine_id=machine_id, exam_id=ex.id,
                      message=f"{case.code} scan started on {machine_id} — door-to-CT {case.actual_door_to_ct:.1f} min")


def close_session(db: Session, ex: ExaminationOrder, sess: ScanSession, *, now: SimNow, machine_id: str,
                  room_in: float, scan_end: float, room_out: float, phases: dict[str, float | None],
                  queue: Iterable[QueueEntry] = (), note: str = "", measured: bool = True) -> None:
    """The patient leaves the room: close the session, the queue entry and the prediction's actual duration.

    `measured=False` when the end was not observed (staff released a room whose scanner never reported it): the
    room is closed, but no duration is recorded, so the session stays out of calibration, training and accuracy.
    """
    ex.status, ex.room_out_at = "completed", now.at(room_out)
    ex.actual_room_min = round(room_out - room_in, 3) if measured else None
    sess.status, sess.room_out_at = "completed", now.at(room_out)
    sess.positioning_min, sess.setup_min = _r(phases.get("positioning")), _r(phases.get("setup"))
    sess.scan_min, sess.turnover_min = _r(phases.get("scan")), _r(phases.get("turnover"))
    sess.total_room_min = ex.actual_room_min
    for q in queue:
        if q.exam_id == ex.id:
            q.status = "done"
    qe = db.scalars(select(QueueEntry).where(QueueEntry.exam_id == ex.id)).first()
    if qe is not None:
        qe.status = "done"
    if measured:
        close_actual(db, ex.id, ex.actual_room_min)
        scan = phases.get("scan")
        message = (f"{ex.patient.pseudo_id} scan complete on {machine_id} ({(scan or 0.0):.1f} min scan, "
                   f"{ex.actual_room_min:.0f} min room){note}")
    else:
        message = f"{ex.patient.pseudo_id} left {machine_id}{note}"
    log_event(db, day=now.day, sim_at=now.at(scan_end), kind="queue.scan_complete", category="queue",
              machine_id=machine_id, exam_id=ex.id, message=message)
    if ex.is_emergency:
        case = db.scalars(select(EmergencyCase).where(EmergencyCase.exam_id == ex.id)).first()
        if case is not None:
            case.status = "completed"
    if ex.category == "TRANSFER":
        trc = db.scalars(select(TransferCase).where(TransferCase.exam_id == ex.id)).first()
        if trc is not None and trc.status == "ct_ready":
            trc.status = "scanned"
    db.flush()
