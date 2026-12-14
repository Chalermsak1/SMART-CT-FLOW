"""Idempotency for sensitive POST operations (``Idempotency-Key`` header)."""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.models import IdempotencyRecord


def request_hash(payload) -> str:  # noqa: ANN001
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def lookup(db: Session, *, key: str | None, user_id: int, scope: str, payload) -> dict | None:  # noqa: ANN001
    """Return the stored response for a replay, None for a first call; 409 if the key was reused differently."""
    if not key:
        return None
    rec = db.scalars(select(IdempotencyRecord).where(
        IdempotencyRecord.key == key, IdempotencyRecord.user_id == user_id, IdempotencyRecord.scope == scope)).first()
    if rec is None:
        return None
    if rec.request_hash != request_hash(payload):
        raise Conflict("Idempotency-Key was already used with a different request body",
                       details={"idempotency_key": key, "scope": scope})
    return {"status_code": rec.status_code, "body": rec.response, "replayed": True}


def store(db: Session, *, key: str | None, user_id: int, scope: str, payload, status_code: int, body: dict) -> None:  # noqa: ANN001
    if not key:
        return
    db.add(IdempotencyRecord(key=key, user_id=user_id, scope=scope, request_hash=request_hash(payload),
                             status_code=status_code, response=body))
