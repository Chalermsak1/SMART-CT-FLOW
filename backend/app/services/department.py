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
IDLE_DEFAULT = 15
ESCALATE_DEFAULT = 3  # minutes an emergency routing may wait for approval before the alert repeats

# What each pathway waits for before a contrast scan. The defaults reproduce the prototype's behaviour before rules
# existed (stroke and trauma do not wait for a kidney result); they are assumptions until the department confirms them.
PATHWAYS = ("stroke", "trauma", "pulmonary_embolism", "acute_abdomen", "referral_urgent", "referral_semi_urgent")
DEFAULT_RULES = {p: {"await_egfr": bool(C.EMERGENCY_PROFILES[p]["await_egfr"]) if p in C.EMERGENCY_PROFILES else True,
                     "hold_until": "reported"} for p in PATHWAYS}


def rules(row: DepartmentSettings) -> dict:
    saved = row.readiness_rules or {}
    return {p: dict(saved.get(p) or DEFAULT_RULES[p]) for p in PATHWAYS}


def readiness_rule(db: Session, pathway: str) -> dict:
    """{"await_egfr": bool, "hold_until": "reported" | "checked"} for a pathway (an emergency type or referral_<urgency>)."""
    if pathway not in DEFAULT_RULES:
        raise ValidationFailed(f"unknown pathway {pathway}")
    return rules(get(db))[pathway]


def pathway_of_transfer(urgency: str) -> str:
    return f"referral_{urgency}"


def get(db: Session) -> DepartmentSettings:
    """The settings row; an unsaved default when the department has not changed anything yet (reads never write)."""
    row = db.get(DepartmentSettings, 1)
    return row if row is not None else DepartmentSettings(id=1, row_version=0, idle_signout_min=IDLE_DEFAULT,
                                                          approval_escalate_min=ESCALATE_DEFAULT, **DEFAULTS)


def escalate_min(row: DepartmentSettings) -> int:
    return row.approval_escalate_min or ESCALATE_DEFAULT


def as_dict(row: DepartmentSettings) -> dict:
    return {
        "opening_min": row.opening_min, "closing_min": row.closing_min,
        "opening": clock(row.opening_min), "closing": clock(row.closing_min),
        "door_to_ct_target_min": row.door_to_ct_target_min, "ct_within_target_min": row.ct_within_target_min,
        "idle_signout_min": row.idle_signout_min or IDLE_DEFAULT, "approval_escalate_min": escalate_min(row),
        "readiness_rules": rules(row), "readiness_rule_defaults": DEFAULT_RULES,
        "readiness_rules_confirmed": row.readiness_rules is not None, "iv_request_text": row.iv_request_text,
        "row_version": row.row_version, "defaults": DEFAULTS,
    }


def update(db: Session, *, user: User, expected_version: int | None, changes: dict) -> DepartmentSettings:
    row = db.get(DepartmentSettings, 1)
    if row is None:
        row = DepartmentSettings(id=1, idle_signout_min=IDLE_DEFAULT, approval_escalate_min=ESCALATE_DEFAULT, **DEFAULTS)
        db.add(row)
        db.flush()
        current = 0
    else:
        current = row.row_version
    if expected_version is not None and expected_version != current:
        raise StaleSchedule(f"settings changed meanwhile (version {current}); reload and apply again",
                            details={"row_version": current})
    idle = changes.pop("idle_signout_min", None)
    escalate = changes.pop("approval_escalate_min", None)
    new_rules = changes.pop("readiness_rules", None)
    iv_text = changes.pop("iv_request_text", None)
    merged = {k: getattr(row, k) for k in EDITABLE} | {k: float(v) for k, v in changes.items() if v is not None}
    if not 0 <= merged["opening_min"] < merged["closing_min"] <= 24 * 60:
        raise ValidationFailed("opening must be before closing, within the day")
    if merged["closing_min"] - merged["opening_min"] < 4 * 60:
        raise ValidationFailed("a service day must be at least 4 hours long")
    if not 5 <= merged["door_to_ct_target_min"] <= merged["ct_within_target_min"] <= 240:
        raise ValidationFailed("targets must satisfy 5 ≤ door-to-CT target ≤ CT-within target ≤ 240 minutes")
    before = {k: getattr(row, k) for k in EDITABLE} | {"idle_signout_min": row.idle_signout_min or IDLE_DEFAULT,
                                                       "approval_escalate_min": escalate_min(row),
                                                       "readiness_rules": rules(row), "iv_request_text": row.iv_request_text}
    for k, v in merged.items():
        setattr(row, k, v)
    if idle is not None:
        if not 5 <= int(idle) <= 120:
            raise ValidationFailed("idle sign-out must be between 5 and 120 minutes")
        row.idle_signout_min = int(idle)
    if escalate is not None:
        if not 1 <= int(escalate) <= 30:
            raise ValidationFailed("the approval escalation time must be between 1 and 30 minutes")
        row.approval_escalate_min = int(escalate)
    if new_rules is not None:
        current_rules = rules(row)
        for p, r in new_rules.items():
            if p not in DEFAULT_RULES:
                raise ValidationFailed(f"unknown pathway {p}")
            if not isinstance(r.get("await_egfr"), bool) or r.get("hold_until") not in ("reported", "checked"):
                raise ValidationFailed(f"{p}: await_egfr must be true or false, hold_until reported or checked")
            current_rules[p] = {"await_egfr": r["await_egfr"], "hold_until": r["hold_until"]}
        row.readiness_rules = current_rules
    if iv_text is not None:
        iv_text = iv_text.strip()
        if len(iv_text) > 120:
            raise ValidationFailed("the IV request is limited to 120 characters")
        row.iv_request_text = iv_text or None
    merged = merged | {"idle_signout_min": row.idle_signout_min or IDLE_DEFAULT, "approval_escalate_min": escalate_min(row),
                       "readiness_rules": rules(row),
                       "iv_request_text": row.iv_request_text}
    row.updated_by = user.id
    db.flush()
    audit(db, user=user, action="department.settings", entity_type="department_settings", entity_id=1,
          detail={"before": before, "after": merged})
    return row
