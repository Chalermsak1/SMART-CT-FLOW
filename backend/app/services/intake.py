"""Creation helpers for pseudonymised patients, examination orders, prep tasks and simulation truth."""

from __future__ import annotations

import secrets
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import catalog as C
from app.models import ExaminationOrder, Patient, PreparationTask, SimState, SimTruth
from app.simulation.synthetic import Truth

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def new_pseudo_id(db: Session) -> str:
    while True:
        pid = "PX-" + "".join(secrets.choice(_ALPHABET) for _ in range(4))
        if db.scalars(select(Patient.id).where(Patient.pseudo_id == pid)).first() is None:
            return pid


def day_seq(exam: ExaminationOrder) -> int:
    """The exam's number within its service day (EX261221-0023 → 23), the seed of its synthetic outcomes. Never the
    database id: PostgreSQL does not reuse ids, so after a reset the same seeded day would get other ids and play out
    differently (SQLite reuses them, which hid this)."""
    return int(exam.accession.rsplit("-", 1)[1])


def next_code(db: Session, key: str, prefix: str, width: int = 3) -> str:
    st = db.get(SimState, 1)
    counters = dict(st.counters or {}) if st else {}
    n = int(counters.get(key, 0)) + 1
    if st is not None:
        counters[key] = n
        st.counters = counters
    return f"{prefix}-{n:0{width}d}"


def create_patient(db: Session, *, hospital_id: int, category: str, mobility: str, isolation: bool = False,
                   age_band: str = "50-59", sex: str = "F", weight_kg: float | None = None, egfr: float | None = None,
                   egfr_recent: bool | None = None, contrast_allergy: bool | None = None, iv_in_situ: bool | None = None,
                   prior_room_min: float | None = None, clinical_note: str | None = None,
                   pseudo_id: str | None = None) -> Patient:
    if pseudo_id and db.scalars(select(Patient.id).where(Patient.pseudo_id == pseudo_id)).first() is not None:
        pseudo_id = None
    p = Patient(pseudo_id=pseudo_id or new_pseudo_id(db), hospital_id=hospital_id, category=category, mobility=mobility,
                isolation=isolation, age_band=age_band, sex=sex, weight_kg=weight_kg, egfr=egfr,
                egfr_recent=egfr_recent, contrast_allergy=contrast_allergy, iv_in_situ=iv_in_situ,
                prior_room_min=prior_room_min, clinical_note=clinical_note, synthetic=True)
    db.add(p)
    db.flush()
    return p


def create_exam(db: Session, *, patient: Patient, protocol: str, contrast: bool, day: date, status: str,
                requested_at: datetime, priority: int = 3, is_emergency: bool = False, priority_set_by: int | None = None,
                priority_reason: str | None = None, appointment_at: datetime | None = None,
                expected_arrival_at: datetime | None = None, transport_min: float = 1.5,
                contrast_screened: bool = True, await_egfr: bool = True) -> ExaminationOrder:
    if protocol not in C.PROTOCOLS:
        raise ValueError(f"unknown protocol {protocol}")
    if C.PROTOCOLS[protocol]["contrast_policy"] == "always":
        contrast = True
    accession = next_code(db, f"acc:{day.isoformat()}", f"EX{day:%y%m%d}", 4)
    while db.scalars(select(ExaminationOrder.id).where(ExaminationOrder.accession == accession)).first() is not None:
        accession = next_code(db, f"acc:{day.isoformat()}", f"EX{day:%y%m%d}", 4)
    ex = ExaminationOrder(
        accession=accession, patient_id=patient.id, protocol_code=protocol, contrast=contrast,
        category=patient.category, priority=priority, priority_set_by=priority_set_by,
        priority_reason=priority_reason, is_emergency=is_emergency, service_day=day, status=status,
        preferred_lane=C.preferred_lane(contrast=contrast, category=patient.category, mobility=patient.mobility,
                                        isolation=patient.isolation),
        requested_at=requested_at, appointment_at=appointment_at, expected_arrival_at=expected_arrival_at)
    ex.patient = patient
    db.add(ex)
    db.flush()
    for i, (kind, uses_bay) in enumerate(C.prep_steps(
            category=patient.category, mobility=patient.mobility, contrast=contrast, egfr_recent=patient.egfr_recent,
            iv_in_situ=patient.iv_in_situ, emergency=is_emergency, contrast_screened=contrast_screened,
            await_egfr=await_egfr)):
        key = C.gown_kind(protocol) if kind == "gown" else kind
        est = transport_min if kind == "ed_transport" else C.PREP[key][0]
        db.add(PreparationTask(exam_id=ex.id, kind=kind, seq=i, required=True, uses_bay=uses_bay, est_min=est))
    db.flush()
    db.refresh(ex)
    return ex


def attach_truth(db: Session, exam: ExaminationOrder, truth: Truth) -> SimTruth:
    """Store simulation ground truth. ``iv_in_room`` is the duration IV cannulation WOULD take in the room;
    whether it applies is decided from the exam (see predictions.iv_in_room_required)."""
    row = SimTruth(exam_id=exam.id, arrival_lateness_min=truth.lateness, prep=truth.prep, positioning=truth.positioning,
                   setup=truth.setup, scan=truth.scan_base, turnover=truth.turnover, iv_in_room=truth.iv_in_room)
    db.add(row)
    return row
