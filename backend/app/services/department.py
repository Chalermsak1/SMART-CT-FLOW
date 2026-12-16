"""Department settings: opening hours and emergency targets, adjusted by each department to its own practice.

The defaults are the demonstration department's: open 08:00–20:00, door-to-CT within 25 minutes (the stroke
fast-track target used in Thai and international guidance) and CT within 60 minutes of arrival (the Thai fast-track
service indicator). A department replaces them with its own.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core import catalog as C
from app.core.errors import StaleSchedule, ValidationFailed
from app.core.timeutil import clock
from app.models import DepartmentSettings, User
from app.services.audit import audit

DEFAULTS = {"opening_min": float(C.OPERATING_START_MIN), "closing_min": float(C.OPERATING_END_MIN),
            "door_to_ct_target_min": 25.0, "ct_within_target_min": 60.0}
EDITABLE = tuple(DEFAULTS)


def get(db: Session) -> DepartmentSettings:
    """The settings row; an unsaved default when the department has not changed anything yet (reads never write)."""
    row = db.get(DepartmentSettings, 1)
    return row if row is not None else DepartmentSettings(id=1, row_version=0, **DEFAULTS)


def as_dict(row: DepartmentSettings) -> dict:
    return {
        "opening_min": row.opening_min, "closing_min": row.closing_min,
        "opening": clock(row.opening_min), "closing": clock(row.closing_min),
        "door_to_ct_target_min": row.door_to_ct_target_min, "ct_within_target_min": row.ct_within_target_min,
        "row_version": row.row_version, "defaults": DEFAULTS,
    }


def update(db: Session, *, user: User, expected_version: int | None, changes: dict) -> DepartmentSettings:
    row = db.get(DepartmentSettings, 1)
    if row is None:
        row = DepartmentSettings(id=1, **DEFAULTS)
        db.add(row)
        db.flush()
        current = 0
    else:
        current = row.row_version
    if expected_version is not None and expected_version != current:
        raise StaleSchedule(f"settings changed meanwhile (version {current}); reload and apply again",
                            details={"row_version": current})
    merged = {k: getattr(row, k) for k in EDITABLE} | {k: float(v) for k, v in changes.items() if v is not None}
    if not 0 <= merged["opening_min"] < merged["closing_min"] <= 24 * 60:
        raise ValidationFailed("opening must be before closing, within the day")
    if merged["closing_min"] - merged["opening_min"] < 4 * 60:
        raise ValidationFailed("a service day must be at least 4 hours long")
    if not 5 <= merged["door_to_ct_target_min"] <= merged["ct_within_target_min"] <= 240:
        raise ValidationFailed("targets must satisfy 5 ≤ door-to-CT target ≤ CT-within target ≤ 240 minutes")
    before = {k: getattr(row, k) for k in EDITABLE}
    for k, v in merged.items():
        setattr(row, k, v)
    row.updated_by = user.id
    db.flush()
    audit(db, user=user, action="department.settings", entity_type="department_settings", entity_id=1,
          detail={"before": before, "after": merged})
    return row
