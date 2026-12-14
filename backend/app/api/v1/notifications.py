"""Notification history, read status (per audience the caller belongs to)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import PageParams, page, require, user_audiences
from app.core.errors import Forbidden, NotFound
from app.core.permissions import Perm
from app.core.timeutil import utcnow
from app.database.session import get_db
from app.models import Notification, User
from app.services.notifications import notification_dict

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("")
def list_notifications(params: PageParams = Depends(), unread: bool | None = None, audience: str | None = None,
                       kind: str | None = None, db: Session = Depends(get_db),
                       user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    auds = user_audiences(user)
    if audience:
        auds = auds & set(audience.split(","))
    stmt = select(Notification).where(Notification.audience.in_(auds))
    if unread is not None:
        stmt = stmt.where(Notification.read_at.is_(None) if unread else Notification.read_at.is_not(None))
    if kind:
        stmt = stmt.where(Notification.kind.in_(kind.split(",")))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    unread_n = db.scalar(select(func.count()).select_from(
        select(Notification).where(Notification.audience.in_(user_audiences(user)), Notification.read_at.is_(None)).subquery()))
    rows = db.scalars(stmt.order_by(Notification.id.desc()).limit(params.limit).offset(params.offset)).all()
    return page([notification_dict(n) for n in rows], total, params) | {"unread": unread_n, "audiences": sorted(auds)}


@router.post("/{nid}/read")
def mark_read(nid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    n = db.get(Notification, nid)
    if n is None:
        raise NotFound("notification not found")
    if n.audience not in user_audiences(user):
        raise Forbidden("notification is for a different audience")
    if n.read_at is None:
        n.read_at, n.read_by = utcnow(), user.id
        db.commit()
    return notification_dict(n)


@router.post("/read-all")
def read_all(db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    res = db.execute(update(Notification).where(Notification.audience.in_(user_audiences(user)),
                                                Notification.read_at.is_(None))
                     .values(read_at=utcnow(), read_by=user.id))
    db.commit()
    return {"marked": res.rowcount}
