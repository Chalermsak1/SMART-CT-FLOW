"""In-app notifications with deduplication, retry with backoff, read status and history."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.timeutil import ensure_utc, to_local_iso, utcnow
from app.models import Notification
from app.services.events import emit
from app.websocket.hub import hub

DEDUP_WINDOW_SIM_MIN = 30.0
BACKOFF_BASE_S = 5.0


def notification_dict(n: Notification) -> dict:
    return {
        "id": n.id, "kind": n.kind, "audience": n.audience, "severity": n.severity, "title": n.title, "body": n.body,
        "exam_id": n.exam_id, "patient_id": n.patient_id, "transfer_id": n.transfer_id, "dedup_key": n.dedup_key,
        "occurrences": n.occurrences, "status": n.status, "attempts": n.attempts,
        "created_at": to_local_iso(n.created_at), "sim_at": to_local_iso(n.sim_at), "delivered_at": to_local_iso(n.delivered_at),
        "read_at": to_local_iso(n.read_at), "payload": n.payload,
    }


def notify(db: Session, *, kind: str, audience: str, title: str, body: str, dedup_key: str, sim_at: datetime | None,
           severity: str = "info", exam_id: int | None = None, patient_id: int | None = None,
           transfer_id: int | None = None, payload: dict | None = None,
           window_min: float = DEDUP_WINDOW_SIM_MIN) -> tuple[Notification, bool]:
    """Create a notification unless an identical one (same dedup key) exists within the window.

    Returns (notification, created).
    """
    existing = db.scalars(
        select(Notification).where(Notification.dedup_key == dedup_key).order_by(Notification.id.desc()).limit(1)
    ).first()
    if existing is not None:
        ref_new = sim_at or utcnow()
        ref_old = existing.sim_at or existing.created_at
        if abs((ensure_utc(ref_new) - ensure_utc(ref_old)).total_seconds()) <= window_min * 60:
            existing.occurrences += 1
            existing.last_seen_at = utcnow()
            if (existing.title, existing.body) != (title, body):
                # Same subject, new content: update in place and re-deliver as unread (no duplicate rows).
                existing.title, existing.body, existing.severity = title, body, severity
                existing.payload = payload or existing.payload
                existing.sim_at = sim_at or existing.sim_at
                existing.read_at = existing.read_by = None
                if existing.status in ("delivered", "undelivered"):
                    existing.status, existing.attempts, existing.next_attempt_at = "queued", 0, utcnow()
            return existing, False
    n = Notification(kind=kind, audience=audience, title=title, body=body, severity=severity, dedup_key=dedup_key,
                     sim_at=sim_at, exam_id=exam_id, patient_id=patient_id, transfer_id=transfer_id,
                     payload=payload or {}, status="queued", next_attempt_at=utcnow())
    db.add(n)
    db.flush()
    return n, True


def dispatch_pending(db: Session, *, now: datetime | None = None, limit: int = 200) -> dict:
    """Deliver queued notifications to connected in-app clients; back off and retry otherwise."""
    now = now or utcnow()
    rows = db.scalars(
        select(Notification)
        .where(Notification.status.in_(("queued", "retrying")),
               or_(Notification.next_attempt_at.is_(None), Notification.next_attempt_at <= now))
        .order_by(Notification.id).limit(limit)
    ).all()
    delivered = retried = failed = 0
    for n in rows:
        n.attempts += 1
        if hub.audience_count(n.audience) > 0:
            n.status = "delivered"
            n.delivered_at = now
            n.next_attempt_at = None
            emit(db, {"type": "notification", "audience": n.audience, "data": notification_dict(n)})
            delivered += 1
        elif n.attempts >= n.max_attempts:
            n.status = "undelivered"
            n.last_error = f"no connected in-app client for audience '{n.audience}' after {n.attempts} attempts"
            n.next_attempt_at = None
            failed += 1
        else:
            n.status = "retrying"
            n.last_error = f"no connected in-app client for audience '{n.audience}'"
            n.next_attempt_at = now + timedelta(seconds=BACKOFF_BASE_S * 2 ** (n.attempts - 1))
            retried += 1
    return {"delivered": delivered, "retrying": retried, "undelivered": failed}
