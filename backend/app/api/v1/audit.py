"""Audit trail and operational events."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import PageParams, page, referring_hospital_id, require
from app.core.permissions import Perm
from app.core.timeutil import to_local_iso
from app.database.session import get_db
from app.models import AuditLog, OperationalEvent, TransferCase, User
from app.services.clock import sim_now
from app.services.events import event_dict

router = APIRouter()


@router.get("/audit", tags=["audit"], summary="The audit trail, newest first (append-only; read by administrators)",
            description="Every matching row, whatever day it was written: the trail is never filtered or trimmed. "
                        "With entity_type and entity_id, note that the SQLite demo database can give a new record the "
                        "id of one wiped by a synthetic-day reset (PostgreSQL never reuses ids); each row's `at` says "
                        "when it was written. A case's own history (GET /cases/{kind}/{id}/audit) keeps only rows "
                        "written since that case existed.")
def audit_log(params: PageParams = Depends(), action: str | None = None, outcome: str | None = None,
              entity_type: str | None = None, entity_id: str | None = None,
              db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_AUDIT))) -> dict:
    stmt = select(AuditLog)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if action:
        stmt = stmt.where(AuditLog.action.like(f"{action}%"))
    if outcome:
        stmt = stmt.where(AuditLog.outcome == outcome)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(AuditLog.id.desc()).limit(params.limit).offset(params.offset)).all()
    return page([{"id": r.id, "at": to_local_iso(r.at), "user_id": r.user_id, "username": r.username, "role": r.role,
                  "action": r.action, "entity_type": r.entity_type, "entity_id": r.entity_id, "outcome": r.outcome,
                  "detail": r.detail, "ip": r.ip, "request_id": r.request_id} for r in rows], total, params)


@router.get("/events", tags=["events"], summary="Operational event log (simulation timeline)")
def events(params: PageParams = Depends(), category: str | None = None, db: Session = Depends(get_db),
           user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    now = sim_now(db)
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None:
        if category and "transfer" not in set(category.split(",")):
            return page([], 0, params)
        own_trs = db.scalars(select(TransferCase).where(TransferCase.referring_hospital_id == ref_hosp_id)).all()
        own_tr_ids = {t.id for t in own_trs}
        own_exam_ids = {t.exam_id for t in own_trs if t.exam_id is not None}
        raw = db.scalars(
            select(OperationalEvent)
            .where(OperationalEvent.service_day == now.day, OperationalEvent.category == "transfer")
            .order_by(OperationalEvent.sim_at.desc(), OperationalEvent.id.desc())
        ).all()
        mine = [e for e in raw if (e.payload or {}).get("transfer_id") in own_tr_ids or e.exam_id in own_exam_ids]
        sliced = mine[params.offset : params.offset + params.limit]
        return page([event_dict(e, now.day) for e in sliced], len(mine), params)
    stmt = select(OperationalEvent).where(OperationalEvent.service_day == now.day)
    if category:
        stmt = stmt.where(OperationalEvent.category.in_(category.split(",")))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(OperationalEvent.sim_at.desc(), OperationalEvent.id.desc())
                      .limit(params.limit).offset(params.offset)).all()
    return page([event_dict(e, now.day) for e in rows], total, params)
