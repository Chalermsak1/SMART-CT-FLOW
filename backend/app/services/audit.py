"""Append-only audit trail."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import AuditLog, User


def audit(db: Session, *, user: User | None, action: str, entity_type: str | None = None, entity_id=None,
          detail: dict | None = None, outcome: str = "success", ip: str | None = None,
          request_id: str | None = None, idempotency_key: str | None = None) -> AuditLog:
    row = AuditLog(user_id=user.id if user else None, username=user.username if user else "system",
                   role=user.role if user else "system", action=action, entity_type=entity_type,
                   entity_id=str(entity_id) if entity_id is not None else None, detail=detail or {}, outcome=outcome,
                   ip=ip, request_id=request_id, idempotency_key=idempotency_key)
    db.add(row)
    return row
