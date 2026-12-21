"""Operational event log + transactional WebSocket outbox.

Messages queued with ``emit`` are published only after the surrounding
transaction commits, and dropped on rollback, so clients never see state that
was not persisted.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core.timeutil import clock, ensure_utc, hospital_tz, to_local_iso
from app.models import OperationalEvent
from app.websocket.hub import hub

_OUTBOX = "ws_outbox"


def emit(db: Session, msg: dict) -> None:
    db.info.setdefault(_OUTBOX, []).append(msg)


@event.listens_for(Session, "after_commit")
def _flush_outbox(session: Session) -> None:
    for msg in session.info.pop(_OUTBOX, []):
        hub.publish(msg)


@event.listens_for(Session, "after_rollback")
def _drop_outbox(session: Session) -> None:
    session.info.pop(_OUTBOX, None)


def event_dict(ev: OperationalEvent, day: date | None = None) -> dict:
    happened_utc = ensure_utc(ev.sim_at)
    recorded_utc = ensure_utc(ev.recorded_at) if ev.recorded_at is not None else happened_utc
    local = happened_utc.astimezone(hospital_tz())
    rec_local = recorded_utc.astimezone(hospital_tz())
    lag_min = round((recorded_utc - happened_utc).total_seconds() / 60.0, 2)
    return {
        "id": ev.id, "kind": ev.kind, "category": ev.category, "machine_id": ev.machine_id, "exam_id": ev.exam_id,
        "message": ev.message, "payload": ev.payload, "sim_at": to_local_iso(happened_utc),
        "happened_at": to_local_iso(happened_utc), "recorded_at": to_local_iso(recorded_utc),
        "clock": local.strftime("%H:%M"), "recorded_clock": rec_local.strftime("%H:%M"),
        "entry_lag_min": lag_min,
        "minute": local.hour * 60 + local.minute + local.second / 60,
        "recorded_minute": rec_local.hour * 60 + rec_local.minute + rec_local.second / 60,
    }


def log_event(db: Session, *, day: date, sim_at: datetime, kind: str, category: str, message: str,
              machine_id: str | None = None, exam_id: int | None = None, payload: dict | None = None,
              recorded_at: datetime | None = None) -> OperationalEvent:
    ev = OperationalEvent(service_day=day, sim_at=sim_at, recorded_at=recorded_at or sim_at, kind=kind,
                          category=category, message=message, machine_id=machine_id, exam_id=exam_id,
                          payload=payload or {})
    db.add(ev)
    db.flush()
    emit(db, {"type": "event", "data": event_dict(ev)})
    return ev


__all__ = ["emit", "log_event", "event_dict", "clock"]
