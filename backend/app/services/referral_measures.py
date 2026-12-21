"""Referral measures for the current service day: how much notice the CT team had, how long things took, and what
was still not known when the patient arrived. All from happened-at times; counts and minutes only, never a patient.

`compute` is pure (plain rows in, numbers out) so its arithmetic is tested exactly; `referral_measures` gathers the
rows from the database.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EmergencyCase, ExaminationOrder, SchedulePlan, TransferCase
from app.models.readiness import FACT_KEYS, ReadinessFact
from app.services.clock import SimNow


@dataclass(frozen=True)
class TransferRow:
    patient_id: int
    requested: float
    accepted: float | None
    arrived: float | None
    room_in: float | None


@dataclass(frozen=True)
class EmergencyRow:
    patient_id: int
    prealert: float | None
    door: float | None  # actual arrival at the door
    door_to_ct: float | None
    forced_room: bool = False


@dataclass(frozen=True)
class FactRow:
    patient_id: int
    key: str
    recorded: float
    status: str
    decision: str | None = None
    reason: str | None = None


@dataclass
class Rows:
    transfers: list[TransferRow] = field(default_factory=list)
    emergencies: list[EmergencyRow] = field(default_factory=list)
    facts: list[FactRow] = field(default_factory=list)
    plans_rejected: int = 0


def stat(values: list[float]) -> dict:
    v = [x for x in values if x is not None]
    if not v:
        return {"n": 0, "median_min": None, "p90_min": None}
    a = np.asarray(v, dtype=float)
    return {"n": len(v), "median_min": round(float(np.median(a)), 1), "p90_min": round(float(np.percentile(a, 90)), 1)}


def compute(rows: Rows) -> dict:
    tr, em = rows.transfers, rows.emergencies
    arrivals = [(t.patient_id, t.arrived) for t in tr if t.arrived is not None]
    arrivals += [(e.patient_id, e.door) for e in em if e.door is not None]
    known: dict[tuple[int, str], float] = {}
    for f in rows.facts:
        k = (f.patient_id, f.key)
        known[k] = min(known.get(k, f.recorded), f.recorded)
    missing = {key: sum(1 for pid, at in arrivals if known.get((pid, key), float("inf")) > at + 1e-9) for key in FACT_KEYS}
    decisions = [f for f in rows.facts if f.key == "outside_imaging" and f.decision]
    return {
        "acceptance_to_arrival": stat([t.arrived - t.accepted for t in tr if t.arrived is not None and t.accepted is not None]),
        "notice_before_arrival": {
            "transfers": stat([t.arrived - t.requested for t in tr if t.arrived is not None]),
            "prealerts": stat([e.door - e.prealert for e in em if e.door is not None and e.prealert is not None]),
        },
        "door_to_ct": {
            "emergencies": stat([e.door_to_ct for e in em if e.door_to_ct is not None]),
            "transfers": stat([t.room_in - t.arrived for t in tr if t.room_in is not None and t.arrived is not None]),
        },
        "missing_on_arrival": {"arrived": len(arrivals), "by_key": missing},
        "reported_then_differed": sum(1 for f in rows.facts if f.status == "differs"),
        "outside_imaging": {
            "use": sum(1 for f in decisions if f.decision == "use"),
            "repeat": sum(1 for f in decisions if f.decision == "repeat"),
            "repeat_reasons": sorted({f.reason for f in decisions if f.decision == "repeat" and f.reason}),
        },
        "overrides": {"plans_rejected": rows.plans_rejected,
                      "emergency_forced_room": sum(1 for e in em if e.forced_room)},
    }


def gather(db: Session, now: SimNow) -> Rows:
    m = now.minutes
    rows = Rows()
    patients: set[int] = set()
    for t in db.scalars(select(TransferCase).join(ExaminationOrder, TransferCase.exam_id == ExaminationOrder.id)
                        .where(ExaminationOrder.service_day == now.day, TransferCase.status != "cancelled")).all():
        rows.transfers.append(TransferRow(t.patient_id, m(t.requested_at), m(t.accepted_at), m(t.arrived_at),
                                          m(t.exam.room_in_at) if t.exam else None))
        patients.add(t.patient_id)
    for c in db.scalars(select(EmergencyCase).join(ExaminationOrder, EmergencyCase.exam_id == ExaminationOrder.id)
                        .where(ExaminationOrder.service_day == now.day, EmergencyCase.status != "cancelled")).all():
        ex = c.exam
        rows.emergencies.append(EmergencyRow(c.patient_id, m(c.prealert_at), m(ex.arrived_at) if ex else None,
                                             c.actual_door_to_ct,
                                             bool((c.analysis or {}).get("forced_machine"))
                                             and c.status in ("approved", "in_scan", "completed")))
        patients.add(c.patient_id)
    if patients:
        for f in db.scalars(select(ReadinessFact).where(ReadinessFact.patient_id.in_(patients))).all():
            d = f.decision or {}
            rows.facts.append(FactRow(f.patient_id, f.key, m(f.first_recorded_at), f.status, d.get("choice"), d.get("reason")))
    rows.plans_rejected = len(db.scalars(select(SchedulePlan.id).where(SchedulePlan.service_day == now.day,
                                                                      SchedulePlan.status == "rejected")).all())
    return rows


def referral_measures(db: Session, now: SimNow) -> dict:
    return {"service_day": now.day.isoformat(), **compute(gather(db, now))}
