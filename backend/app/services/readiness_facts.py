"""The readiness card: what is known before a contrast CT, who said so, how, and whether it was checked.

Rules (each pinned by a test in test_readiness_facts.py):
- 'Not known' is a state of its own and is never stored or shown as 'no'.
- A reported value never counts as checked. Once checked (or found to differ) it is not overwritten by a later report.
- A 'yes' to a previous contrast reaction or kidney disease, and any value that differs from the original, notifies
  the radiologists; the contrast screen is not complete until a radiologist acknowledges the 'yes'.
- The card never judges a value (no eGFR threshold, no colour): the department's rules only say what is waited for.
- This module is the only place facts touch preparation tasks and patient columns (sync), so nothing is typed twice.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.timeutil import to_local_iso
from app.models import ExaminationOrder, Patient, PreparationTask, User
from app.models.readiness import CHANNELS, FACT_KEYS, ReadinessFact
from app.services.audit import audit
from app.services.clock import SimNow
from app.services.notifications import notify

TRI_KEYS = ("prev_contrast_reaction", "kidney_risk")
TRI_VALUES = ("yes", "no", "unknown")
LABEL = {"prev_contrast_reaction": "previous contrast reaction", "kidney_risk": "kidney disease / dialysis",
         "egfr": "eGFR", "iv_line": "IV line", "weight": "weight", "outside_imaging": "imaging done elsewhere"}
CHANNEL_LABEL = {"phone": "phone", "line": "LINE", "radio": "radio", "paper": "referral paper", "patient": "patient",
                 "crew": "ambulance crew", "ed": "ED", "moph_refer": "MOPH Refer"}


# ------------------------------------------------------------------------------------------- values
def validate_value(key: str, value: object) -> object:
    """The value in its stored form, or ValidationFailed. Only shape and possible ranges are checked: no judgement."""
    if key not in FACT_KEYS:
        raise NotFound(f"unknown readiness item {key}")
    if key in TRI_KEYS:
        if value not in TRI_VALUES:
            raise ValidationFailed(f"{LABEL[key]}: answer yes, no or unknown")
        return value
    if not isinstance(value, dict):
        raise ValidationFailed(f"{LABEL[key]}: expected an object")
    if key == "egfr":
        v, d = value.get("value"), value.get("test_date")
        if isinstance(v, bool) or not isinstance(v, int | float) or not 0 <= v <= 200:
            raise ValidationFailed("eGFR must be a number from 0 to 200")
        if d is not None and (not isinstance(d, str) or len(d.strip()) > 20):
            raise ValidationFailed("eGFR test date: up to 20 characters")
        return {"value": float(v), "test_date": d.strip() or None if isinstance(d, str) else None}
    if key == "weight":
        kg = value.get("kg")
        if isinstance(kg, bool) or not isinstance(kg, int | float) or not 0 < kg < 400:
            raise ValidationFailed("weight must be between 0 and 400 kg")
        return {"kg": float(kg)}
    if key == "iv_line":
        text = value.get("text")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 60:
            raise ValidationFailed("IV line: describe size and site in up to 60 characters")
        return {"text": text.strip()}
    # outside_imaging
    if value.get("none") is True and set(value) == {"none"}:
        return {"none": True}
    text = value.get("text")
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 120:
        raise ValidationFailed("imaging done elsewhere: 'none', or what and when in up to 120 characters")
    return {"text": text.strip()}


def _needs_ack(f: ReadinessFact) -> bool:
    return f.ack_by is None and ((f.key in TRI_KEYS and f.value == "yes") or f.status == "differs")


def state_of(f: ReadinessFact | None, key: str, rule: dict) -> str:
    if f is None:
        return "not_awaited" if key == "egfr" and not rule.get("await_egfr", True) else "not_known"
    return f.status


# --------------------------------------------------------------------------------------------- reads
def facts_for(db: Session, patient_id: int) -> dict[str, ReadinessFact]:
    return {f.key: f for f in db.scalars(select(ReadinessFact).where(ReadinessFact.patient_id == patient_id)).all()}


def _name(db: Session, uid: int | None) -> str | None:
    if uid is None:
        return None
    u = db.get(User, uid)
    return u.full_name if u else None


def fact_dict(db: Session, key: str, f: ReadinessFact | None, rule: dict) -> dict:
    out = {"key": key, "label": LABEL[key], "state": state_of(f, key, rule), "value": None, "reported_value": None,
           "channel": None, "source_note": None, "happened_at": None, "recorded_at": None, "recorded_by": None,
           "checked_by": None, "checked_at": None, "ack_by": None, "ack_at": None, "needs_ack": False}
    if f is None:
        return out
    return out | {
        "value": f.value, "reported_value": f.reported_value, "channel": f.channel, "source_note": f.source_note,
        "happened_at": to_local_iso(f.happened_at), "recorded_at": to_local_iso(f.recorded_at),
        "recorded_by": _name(db, f.recorded_by), "checked_by": _name(db, f.checked_by),
        "checked_at": to_local_iso(f.checked_at), "ack_by": _name(db, f.ack_by), "ack_at": to_local_iso(f.ack_at),
        "needs_ack": _needs_ack(f),
    }


def decision_dict(db: Session, f: ReadinessFact | None) -> dict | None:
    if f is None or not f.decision:
        return None
    return {"choice": f.decision.get("choice"), "reason": f.decision.get("reason"), "by": _name(db, f.decided_by),
            "at": to_local_iso(f.decided_at)}


# -------------------------------------------------------------------------------------------- writes
def _tri_to_bool(v: str) -> bool | None:
    return {"yes": True, "no": False}.get(v)


def _sync_patient(p: Patient, key: str, value: object) -> None:
    """Patient columns follow the card, so other screens and the planner never need the same thing typed again."""
    if key == "prev_contrast_reaction":
        p.contrast_allergy = _tri_to_bool(value)
    elif key == "egfr":
        p.egfr, p.egfr_recent = value["value"], True
    elif key == "iv_line":
        p.iv_in_situ = True
    elif key == "weight":
        p.weight_kg = value["kg"]


def _alert(db: Session, *, code: str, patient: Patient, exam: ExaminationOrder | None, key: str, title: str,
           body: str, now: SimNow, why: str) -> None:
    notify(db, kind="readiness.review", audience="staff", severity="warning", title=title, body=body,
           dedup_key=f"readiness:{patient.id}:{key}:{why}", sim_at=now.utc, exam_id=exam.id if exam else None,
           patient_id=patient.id, payload={"key": key, "why": why})


def report(db: Session, *, code: str, patient: Patient, exam: ExaminationOrder | None, key: str, value: object,
           channel: str, note: str | None, happened_at: datetime, rule: dict, user: User, now: SimNow) -> ReadinessFact:
    value = validate_value(key, value)
    if channel not in CHANNELS:
        raise ValidationFailed(f"channel must be one of {', '.join(CHANNELS)}")
    f = facts_for(db, patient.id).get(key)
    if f is not None and f.status in ("checked", "differs"):
        raise Conflict(f"{LABEL[key]} was already checked against the original; record a difference instead")
    if f is None:
        f = ReadinessFact(patient_id=patient.id, key=key, status="reported", channel=channel, happened_at=happened_at,
                          recorded_at=now.utc, first_recorded_at=now.utc, recorded_by=user.id)
        db.add(f)
    elif f.value != value:
        f.ack_by = f.ack_at = None  # a new answer needs a new acknowledgement
        f.row_version += 1
    f.value, f.status, f.channel = value, "reported", channel
    f.source_note = (note or "").strip()[:120] or None
    f.happened_at, f.recorded_at, f.recorded_by = happened_at, now.utc, user.id
    _sync_patient(patient, key, value)
    db.flush()
    audit(db, user=user, action="readiness.report", entity_type="patient", entity_id=patient.id,
          detail={"case": code, "key": key, "value": value, "channel": channel, "note": f.source_note,
                  "happened_at": to_local_iso(happened_at), "recorded_at": to_local_iso(now.utc)})
    if key in TRI_KEYS and value == "yes":
        _alert(db, code=code, patient=patient, exam=exam, key=key, now=now, why="yes",
               title=f"{code}: {LABEL[key]} reported — radiologist to review before contrast",
               body=f"Reported by {CHANNEL_LABEL[channel]}. The contrast screen stays open until a radiologist acknowledges.")
    sync(db, patient=patient, exam=exam, rule=rule, now=now)
    return f


def check(db: Session, *, code: str, patient: Patient, exam: ExaminationOrder | None, key: str, matches: bool,
          original_value: object | None, rule: dict, user: User, now: SimNow) -> ReadinessFact:
    if key not in FACT_KEYS:
        raise NotFound(f"unknown readiness item {key}")
    f = facts_for(db, patient.id).get(key)
    if f is None:
        raise Conflict(f"nothing was reported for {LABEL[key]}; add it from the original, then check")
    if f.status != "reported":
        raise Conflict(f"{LABEL[key]} was already checked")
    f.checked_by, f.checked_at = user.id, now.utc
    f.row_version += 1
    if matches:
        f.status = "checked"
    else:
        if original_value is None:
            raise ValidationFailed("a difference needs the value from the original")
        original = validate_value(key, original_value)
        f.reported_value, f.value, f.status = f.value, original, "differs"
        f.ack_by = f.ack_at = None
        _sync_patient(patient, key, original)
        _alert(db, code=code, patient=patient, exam=exam, key=key, now=now, why="differs",
               title=f"{code}: {LABEL[key]} differs from what was reported",
               body="Checked against the original document; the original's value is now used. Please review.")
    db.flush()
    audit(db, user=user, action="readiness.check", entity_type="patient", entity_id=patient.id,
          detail={"case": code, "key": key, "matches": matches, "value": f.value, "reported_value": f.reported_value,
                  "recorded_at": to_local_iso(now.utc)})
    sync(db, patient=patient, exam=exam, rule=rule, now=now)
    return f


def acknowledge(db: Session, *, code: str, patient: Patient, exam: ExaminationOrder | None, key: str, rule: dict,
                user: User, now: SimNow) -> ReadinessFact:
    f = facts_for(db, patient.id).get(key)
    if f is None or not _needs_ack(f):
        raise Conflict(f"nothing to acknowledge for {LABEL.get(key, key)}")
    f.ack_by, f.ack_at = user.id, now.utc
    f.row_version += 1
    db.flush()
    audit(db, user=user, action="readiness.acknowledge", entity_type="patient", entity_id=patient.id,
          detail={"case": code, "key": key, "value": f.value, "recorded_at": to_local_iso(now.utc)})
    sync(db, patient=patient, exam=exam, rule=rule, now=now)
    return f


def decide_outside_imaging(db: Session, *, code: str, patient: Patient, choice: str, reason: str | None, user: User,
                           now: SimNow) -> ReadinessFact:
    f = facts_for(db, patient.id).get("outside_imaging")
    if f is None or not isinstance(f.value, dict) or "text" not in f.value:
        raise Conflict("no imaging done elsewhere has been recorded for this patient")
    if choice not in ("use", "repeat"):
        raise ValidationFailed("choose use or repeat")
    reason = (reason or "").strip()
    if choice == "repeat" and len(reason) < 3:
        raise ValidationFailed("repeating a scan done elsewhere needs a reason")
    f.decision = {"choice": choice, "reason": reason[:200] or None}
    f.decided_by, f.decided_at = user.id, now.utc
    f.row_version += 1
    db.flush()
    audit(db, user=user, action="readiness.outside_imaging", entity_type="patient", entity_id=patient.id,
          detail={"case": code, "choice": choice, "reason": f.decision["reason"], "recorded_at": to_local_iso(now.utc)})
    return f


# --------------------------------------------------------------------------------------------- sync
def sync(db: Session, *, patient: Patient, exam: ExaminationOrder | None, rule: dict, now: SimNow) -> list[str]:
    """Complete the preparation tasks the card now covers. Only pending → done; never touches a task a person
    completed or waived, and never moves a task back. Returns the kinds it completed."""
    if exam is None:
        return []
    facts = facts_for(db, patient.id)
    need_checked = rule.get("hold_until") == "checked"

    def level(f: ReadinessFact | None) -> bool:
        return f is not None and (f.status in ("checked", "differs") if need_checked else True)

    def answered(k: str) -> bool:
        f = facts.get(k)
        return level(f) and f.value in ("yes", "no") and not (f.value == "yes" and f.ack_by is None)

    ready = {
        "screening": all(answered(k) for k in TRI_KEYS),
        "lab_egfr": level(facts.get("egfr")) and isinstance(facts["egfr"].value, dict),
        "iv_cannulation": level(facts.get("iv_line")),
    }
    source = {"screening": facts.get("prev_contrast_reaction"), "lab_egfr": facts.get("egfr"),
              "iv_cannulation": facts.get("iv_line")}
    done: list[str] = []
    for t in db.scalars(select(PreparationTask).where(PreparationTask.exam_id == exam.id)).all():
        if t.kind not in ready or not ready[t.kind] or t.status not in ("pending", "in_progress"):
            continue
        src = source[t.kind]
        when = now.minutes(src.recorded_at)
        t.status, t.completed_at = "done", now.utc
        t.started_at = t.started_at or now.utc
        t.actual_min = 0.0 if t.actual_min is None else t.actual_min
        t.note = f"readiness card: {src.channel} {int(when // 60) % 24:02d}:{int(when % 60):02d}"[:200]
        done.append(t.kind)
    if done:
        db.flush()
    return done
