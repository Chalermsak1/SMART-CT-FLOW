"""Operational event log + transactional WebSocket outbox.

Messages queued with ``emit`` are published only after the surrounding
transaction commits, and dropped on rollback, so clients never see state that
was not persisted.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core.timeutil import clock, hospital_tz, to_local_iso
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
    local = ev.sim_at.astimezone(hospital_tz())
    return {
        "id": ev.id, "kind": ev.kind, "category": ev.category, "machine_id": ev.machine_id, "exam_id": ev.exam_id,
        "message": ev.message, "payload": ev.payload, "sim_at": to_local_iso(ev.sim_at),
        "clock": local.strftime("%H:%M"), "minute": local.hour * 60 + local.minute + local.second / 60,
    }


def log_event(db: Session, *, day: date, sim_at: datetime, kind: str, category: str, message: str,
              machine_id: str | None = None, exam_id: int | None = None, payload: dict | None = None) -> OperationalEvent:
    ev = OperationalEvent(service_day=day, sim_at=sim_at, kind=kind, category=category, message=message,
                          machine_id=machine_id, exam_id=exam_id, payload=payload or {})
    db.add(ev)
    db.flush()
    emit(db, {"type": "event", "data": event_dict(ev)})
    return ev


__all__ = ["emit", "log_event", "event_dict", "clock"]
