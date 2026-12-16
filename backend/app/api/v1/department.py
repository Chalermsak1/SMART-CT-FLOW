"""Department settings: opening hours and emergency targets, set by the department to its own practice."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import ops_write, require
from app.core.permissions import Perm
from app.database.session import get_db
from app.models import User
from app.schemas.requests import DepartmentSettingsUpdate
from app.services import department as D

router = APIRouter(prefix="/department", tags=["department"])


@router.get("/settings", summary="Opening hours and emergency targets in use")
def get_settings(db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    return D.as_dict(D.get(db))


@router.put("/settings", summary="Change opening hours or emergency targets (audited; optimistic concurrency)")
def put_settings(body: DepartmentSettingsUpdate, db: Session = Depends(get_db),
                 user: User = Depends(require(Perm.MANAGE_DEPARTMENT))) -> dict:
    with ops_write():
        row = D.update(db, user=user, expected_version=body.expected_version,
                       changes=body.model_dump(exclude={"expected_version"}))
        db.commit()
        return D.as_dict(row)
