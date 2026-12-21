"""Notification history, read status (per audience the caller belongs to)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.deps import PageParams, page, referring_hospital_id, require, user_audiences
from app.core.errors import Forbidden, NotFound
from app.core.permissions import Perm
from app.core.timeutil import utcnow
from app.database.session import get_db
from app.models import Notification, TransferCase, User
from app.services.notifications import notification_dict

router = APIRouter(prefix="/notifications", tags=["notifications"])
PATIENT_AUDIENCES = frozenset({"opd", "ipd"})


def _own_transfer_ids(db: Session, ref_hosp_id: int) -> set[int]:
    return set(db.scalars(select(TransferCase.id).where(TransferCase.referring_hospital_id == ref_hosp_id)).all())


def _merge_key(n: Notification) -> tuple:
    return (n.kind, n.transfer_id, n.exam_id, n.title, n.body)


def _merge_duplicates(rows: list[Notification]) -> list[dict]:
    """Collapse cross-audience duplicate rows (e.g. a transfer alert sent to both 'transfer' and 'staff')
    into one entry so multi-audience roles never see duplicates or inflated unread counts."""
    merged: dict[tuple, dict] = {}
    order: list[tuple] = []
    for n in rows:
        k = _merge_key(n)
        d = notification_dict(n)
        if k not in merged:
            merged[k] = d
            order.append(k)
        else:
            prev = merged[k]
            prev["occurrences"] = prev["occurrences"] + d["occurrences"]
            if prev["read_at"] is not None and d["read_at"] is None:
                prev["read_at"] = None
    return [merged[k] for k in order]


@router.get("")
def list_notifications(params: PageParams = Depends(), unread: bool | None = None, audience: str | None = None,
                       kind: str | None = None, db: Session = Depends(get_db),
                       user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    all_auds = user_audiences(user)
    auds = all_auds & set(audience.split(",")) if audience else set(all_auds)
    ref_hosp_id = referring_hospital_id(user)
    own_trs = _own_transfer_ids(db, ref_hosp_id) if ref_hosp_id is not None else None
    if not auds or (own_trs is not None and not own_trs):
        return page([], 0, params) | {"unread": 0, "staff_unread": 0, "audiences": sorted(auds)}

    base = select(Notification).where(Notification.audience.in_(all_auds))
    if own_trs is not None:
        base = base.where(Notification.transfer_id.in_(own_trs))
    all_rows = db.scalars(base.order_by(Notification.id.desc())).all()

    filtered = [n for n in all_rows if n.audience in auds]
    if kind:
        kinds = set(kind.split(","))
        filtered = [n for n in filtered if n.kind in kinds]
    merged_filtered = _merge_duplicates(filtered)
    if unread is not None:
        merged_filtered = [d for d in merged_filtered if (d["read_at"] is None) is unread]

    merged_all = _merge_duplicates(all_rows)
    unread_n = sum(1 for d in merged_all if d["read_at"] is None)
    staff_rows = [n for n in all_rows if n.audience not in PATIENT_AUDIENCES]
    staff_unread = sum(1 for d in _merge_duplicates(staff_rows) if d["read_at"] is None) if (all_auds - PATIENT_AUDIENCES) else unread_n

    sliced = merged_filtered[params.offset : params.offset + params.limit]
    return page(sliced, len(merged_filtered), params) | {
        "unread": unread_n,
        "staff_unread": staff_unread,
        "audiences": sorted(auds),
    }


@router.post("/{nid}/read")
def mark_read(nid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    n = db.get(Notification, nid)
    if n is None:
        raise NotFound("notification not found")
    auds = user_audiences(user)
    if n.audience not in auds:
        raise Forbidden("notification is for a different audience")
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None and n.transfer_id not in _own_transfer_ids(db, ref_hosp_id):
        raise Forbidden("notification belongs to another hospital's referral")
    now = utcnow()
    if n.read_at is None:
        n.read_at, n.read_by = now, user.id
    # Also mark any cross-audience duplicate sibling read for this user's audiences.
    db.execute(
        update(Notification)
        .where(
            Notification.audience.in_(auds),
            Notification.read_at.is_(None),
            Notification.kind == n.kind,
            Notification.title == n.title,
            Notification.body == n.body,
            Notification.transfer_id == n.transfer_id if n.transfer_id is not None else Notification.transfer_id.is_(None),
            Notification.exam_id == n.exam_id if n.exam_id is not None else Notification.exam_id.is_(None),
        )
        .values(read_at=now, read_by=user.id)
    )
    db.commit()
    return notification_dict(n)


@router.post("/read-all")
def read_all(db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    stmt = update(Notification).where(
        Notification.audience.in_(user_audiences(user)),
        Notification.read_at.is_(None),
    )
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None:
        own_trs = _own_transfer_ids(db, ref_hosp_id)
        if not own_trs:
            return {"marked": 0}
        stmt = stmt.where(Notification.transfer_id.in_(own_trs))
    res = db.execute(stmt.values(read_at=utcnow(), read_by=user.id))
    db.commit()
    return {"marked": res.rowcount}
