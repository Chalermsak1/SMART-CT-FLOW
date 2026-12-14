"""Audit trail and operational events."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import PageParams, page, require
from app.core.permissions import Perm
from app.core.timeutil import to_local_iso
from app.database.session import get_db
from app.models import AuditLog, OperationalEvent, User
from app.services.clock import sim_now
from app.services.events import event_dict

router = APIRouter()


@router.get("/audit", tags=["audit"])
def audit_log(params: PageParams = Depends(), action: str | None = None, outcome: str | None = None,
              db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_AUDIT))) -> dict:
    stmt = select(AuditLog)
    if action:
        stmt = stmt.where(AuditLog.action.like(f"{action}%"))
    if outcome:
        stmt = stmt.where(AuditLog.outcome == outcome)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(AuditLog.id.desc()).limit(params.limit).offset(params.offset)).all()
    return page([{"id": r.id, "at": to_local_iso(r.at), "user_id": r.user_id, "role": r.role, "action": r.action,
                  "entity_type": r.entity_type, "entity_id": r.entity_id, "outcome": r.outcome, "detail": r.detail,
                  "ip": r.ip, "request_id": r.request_id} for r in rows], total, params)


@router.get("/events", tags=["events"], summary="Operational event log (simulation timeline)")
def events(params: PageParams = Depends(), category: str | None = None, db: Session = Depends(get_db),
           _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    now = sim_now(db)
    stmt = select(OperationalEvent).where(OperationalEvent.service_day == now.day)
    if category:
        stmt = stmt.where(OperationalEvent.category.in_(category.split(",")))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(OperationalEvent.sim_at.desc(), OperationalEvent.id.desc())
                      .limit(params.limit).offset(params.offset)).all()
    return page([event_dict(e, now.day) for e in rows], total, params)
