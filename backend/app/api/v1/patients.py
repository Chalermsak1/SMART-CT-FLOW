"""Patients and examination orders (pseudonymised, synthetic)."""

from __future__ import annotations

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import PageParams, can_read_clinical, ops_write, page, referring_hospital_id, require
from app.core import catalog as C
from app.core.errors import Conflict, Forbidden, NotFound, SafetyViolation, StaleSchedule
from app.core.permissions import Perm
from app.core.timeutil import to_local_iso
from app.database.session import get_db
from app.models import (
    ExaminationOrder, Hospital, Patient, PredictionResult, QueueEntry, ScanSession, User,
)
from app.schemas.requests import ExamCreate, PatientCreate, PatientUpdate, PriorityUpdate
from app.services import schedule as S
from app.services.audit import audit
from app.services.clock import sim_now
from app.services.events import log_event
from app.services.intake import attach_truth, create_exam, create_patient, day_seq
from app.services.predictions import refresh_estimates
from app.simulation.synthetic import sample_truth

router = APIRouter()
CLINICAL_FIELDS = ("age_band", "sex", "weight_kg", "egfr", "egfr_recent", "contrast_allergy", "iv_in_situ",
                   "prior_room_min", "clinical_note")


def patient_dict(p: Patient, clinical: bool) -> dict:
    d = {"id": p.id, "pseudo_id": p.pseudo_id, "category": p.category, "mobility": p.mobility,
         "isolation": p.isolation, "hospital_id": p.hospital_id, "synthetic": p.synthetic,
         "created_at": to_local_iso(p.created_at), "clinical_fields_redacted": not clinical}
    if clinical:
        d.update({k: getattr(p, k) for k in CLINICAL_FIELDS})
    return d


def exam_dict(e: ExaminationOrder, now, clinical: bool, detail: bool = False) -> dict:  # noqa: ANN001
    m = now.minutes
    d = {"id": e.id, "accession": e.accession, "patient_id": e.patient_id, "pseudo_id": e.patient.pseudo_id,
         "protocol": e.protocol_code, "protocol_label": C.PROTOCOLS[e.protocol_code]["name"], "contrast": e.contrast,
         "category": e.category, "priority": e.priority, "priority_reason": e.priority_reason,
         "is_emergency": e.is_emergency, "status": e.status, "preferred_lane": e.preferred_lane,
         "machine_id": e.assigned_machine_id, "rerouted_count": e.rerouted_count, "row_version": e.row_version,
         "service_day": e.service_day.isoformat(),
         "times": {k: m(getattr(e, f"{k}_at")) for k in ("requested", "appointment", "expected_arrival", "arrived", "ready",
                                                           "room_in", "scan_start", "scan_end", "room_out")},
         "estimate": {"p50": e.est_p50, "p80": e.est_p80, "p90": e.est_p90}, "actual_room_min": e.actual_room_min,
         "active_prep_min": e.active_prep_min}
    if detail:
        d["prep_tasks"] = [{"kind": t.kind, "status": t.status, "required": t.required, "uses_bay": t.uses_bay,
                            "bay": t.bay, "est_min": t.est_min, "actual_min": t.actual_min, "started": m(t.started_at),
                            "completed": m(t.completed_at)} for t in e.prep_tasks]
        d["patient"] = patient_dict(e.patient, clinical)
    return d


@router.get("/patients", tags=["patients"])
def list_patients(params: PageParams = Depends(), category: str | None = None, q: str | None = None,
                  db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    stmt = select(Patient)
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None:
        stmt = stmt.where(Patient.hospital_id == ref_hosp_id)
    if category:
        stmt = stmt.where(Patient.category == category)
    if q:
        stmt = stmt.where(Patient.pseudo_id.ilike(f"%{q}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Patient.id).limit(params.limit).offset(params.offset)).all()
    return page([patient_dict(p, can_read_clinical(user)) for p in rows], total, params)


@router.get("/patients/{patient_id}", tags=["patients"])
def get_patient(patient_id: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    p = db.get(Patient, patient_id)
    if p is None:
        raise NotFound("patient not found")
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None and p.hospital_id != ref_hosp_id:
        raise Forbidden("You may only view patients from your own hospital's referrals")
    clinical = can_read_clinical(user)
    if clinical:
        audit(db, user=user, action="patient.view_clinical", entity_type="patient", entity_id=p.id)
        db.commit()
    return patient_dict(p, clinical)


@router.post("/patients", tags=["patients"], status_code=201)
def create_patient_ep(body: PatientCreate, db: Session = Depends(get_db),
                      user: User = Depends(require(Perm.MANAGE_PATIENTS))) -> dict:
    ref_hosp_id = referring_hospital_id(user)
    hosp_id = ref_hosp_id if ref_hosp_id is not None else db.scalars(select(Hospital).where(Hospital.role == "receiving")).first().id
    p = create_patient(db, hospital_id=hosp_id, **body.model_dump())
    audit(db, user=user, action="patient.create", entity_type="patient", entity_id=p.id, detail={"category": p.category})
    db.commit()
    return patient_dict(p, True)


@router.patch("/patients/{patient_id}", tags=["patients"])
def update_patient(patient_id: int, body: PatientUpdate, db: Session = Depends(get_db),
                   user: User = Depends(require(Perm.MANAGE_PATIENTS))) -> dict:
    p = db.get(Patient, patient_id)
    if p is None:
        raise NotFound("patient not found")
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None and p.hospital_id != ref_hosp_id:
        raise Forbidden("You may only update patients from your own hospital's referrals")
    changes = body.model_dump(exclude_none=True)
    for k, v in changes.items():
        setattr(p, k, v)
    audit(db, user=user, action="patient.update", entity_type="patient", entity_id=p.id, detail={"fields": sorted(changes)})
    db.commit()
    return patient_dict(p, True)


@router.delete("/patients/{patient_id}", tags=["patients"], status_code=204)
def delete_patient(patient_id: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.MANAGE_PATIENTS))) -> None:
    p = db.get(Patient, patient_id)
    if p is None:
        raise NotFound("patient not found")
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None and p.hospital_id != ref_hosp_id:
        raise Forbidden("You may only delete patients from your own hospital's referrals")
    if db.scalars(select(ExaminationOrder.id).where(ExaminationOrder.patient_id == p.id)).first() is not None:
        raise Conflict("patient has examination orders; cancel them instead of deleting the patient")
    db.delete(p)
    audit(db, user=user, action="patient.delete", entity_type="patient", entity_id=patient_id)
    db.commit()


# ---------------------------------------------------------------------------------------- exams
@router.get("/examinations", tags=["examinations"])
def list_exams(params: PageParams = Depends(), status: str | None = None, machine_id: str | None = None,
               category: str | None = None, emergency: bool | None = None, db: Session = Depends(get_db),
               user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    now = sim_now(db)
    stmt = select(ExaminationOrder).where(ExaminationOrder.service_day == now.day)
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None:
        stmt = stmt.join(Patient, Patient.id == ExaminationOrder.patient_id).where(Patient.hospital_id == ref_hosp_id)
    if status:
        stmt = stmt.where(ExaminationOrder.status.in_(status.split(",")))
    if machine_id:
        stmt = stmt.where(ExaminationOrder.assigned_machine_id == machine_id)
    if category:
        stmt = stmt.where(ExaminationOrder.category == category)
    if emergency is not None:
        stmt = stmt.where(ExaminationOrder.is_emergency == emergency)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.options(selectinload(ExaminationOrder.patient)).order_by(ExaminationOrder.id)
                      .limit(params.limit).offset(params.offset)).all()
    return page([exam_dict(e, now, can_read_clinical(user)) for e in rows], total, params)


@router.get("/examinations/{exam_id}", tags=["examinations"])
def get_exam(exam_id: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    e = db.get(ExaminationOrder, exam_id)
    if e is None:
        raise NotFound("examination not found")
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None and e.patient.hospital_id != ref_hosp_id:
        raise Forbidden("You may only view examinations for your own hospital's referrals")
    now = sim_now(db)
    d = exam_dict(e, now, can_read_clinical(user), detail=True)
    sess = db.scalars(select(ScanSession).where(ScanSession.exam_id == e.id)).first()
    if sess:
        d["session"] = {"machine_id": sess.machine_id, "status": sess.status, "positioning_min": sess.positioning_min,
                        "setup_min": sess.setup_min, "scan_min": sess.scan_min, "turnover_min": sess.turnover_min,
                        "total_room_min": sess.total_room_min, "predicted_p50": sess.predicted_p50,
                        "predicted_p90": sess.predicted_p90}
    q = db.scalars(select(QueueEntry).where(QueueEntry.exam_id == e.id)).first()
    if q:
        d["queue"] = {"machine_id": q.machine_id, "position": q.position, "status": q.status, "plan_id": q.plan_id,
                      "planned_start": now.minutes(q.planned_start_at), "projected_start": now.minutes(q.projected_start_at),
                      "lane_assist": q.lane_assist}
    preds = db.scalars(select(PredictionResult).where(PredictionResult.exam_id == e.id).order_by(PredictionResult.id)).all()
    d["predictions"] = [{"kind": r.kind, "model": r.model_label, "p50": round(r.p50, 2), "p80": round(r.p80, 2),
                         "p90": round(r.p90, 2), "actual": r.actual, "abs_error": r.abs_error} for r in preds]
    return d


@router.post("/examinations", tags=["examinations"], status_code=201)
def create_exam_ep(body: ExamCreate, db: Session = Depends(get_db), user: User = Depends(require(Perm.MANAGE_EXAMS))) -> dict:
    with ops_write():
        now = sim_now(db)
        p = db.get(Patient, body.patient_id)
        if p is None:
            raise NotFound("patient not found")
        if p.category == "ER":
            raise Conflict("ER patients are registered through /emergencies")
        # Clinical priority is never assigned automatically from patient category or referral metadata;
        # only authorised clinical staff (Perm.SET_PRIORITY) may elevate priority via PUT /examinations/{id}/priority.
        ex = create_exam(db, patient=p, protocol=body.protocol, contrast=body.contrast, priority=3, day=now.day,
                         status="scheduled", requested_at=now.utc, priority_set_by=None, priority_reason=None)
        appt = body.appointment_minute if body.appointment_minute is not None else now.minute + 45
        lead = sum(t.est_min for t in ex.prep_tasks) + 6
        ex.appointment_at, ex.expected_arrival_at = now.at(appt), now.at(max(now.minute, appt - lead))
        rng = np.random.default_rng(70_000 + day_seq(ex))
        attach_truth(db, ex, sample_truth(rng, protocol=ex.protocol_code, contrast=ex.contrast, mobility=p.mobility,
                                          category=p.category, isolation=p.isolation))
        refresh_estimates(ex, p)
        db.flush()
        plan = S.propose(db, user=user, now=now, kind="reoptimize", reason=f"Add {ex.accession} ({p.pseudo_id}) to the schedule")
        audit(db, user=user, action="exam.create", entity_type="exam", entity_id=ex.id, detail={"plan_id": plan.id})
        db.commit()
        out = exam_dict(ex, now, True, detail=True)
        out["proposed_plan"] = S.plan_summary(plan)
        return out


@router.put("/examinations/{exam_id}/priority", tags=["examinations"])
def set_priority(exam_id: int, body: PriorityUpdate, db: Session = Depends(get_db),
                 user: User = Depends(require(Perm.SET_PRIORITY))) -> dict:
    with ops_write():
        e = db.get(ExaminationOrder, exam_id)
        if e is None:
            raise NotFound("examination not found")
        if body.expected_row_version is not None and body.expected_row_version != e.row_version:
            raise StaleSchedule(f"examination changed concurrently (row_version {e.row_version})")
        if e.started:
            raise SafetyViolation("priority cannot change once the patient is in the room")
        old = e.priority
        e.priority, e.priority_reason, e.priority_set_by = body.priority, body.reason, user.id
        now = sim_now(db)
        log_event(db, day=now.day, sim_at=now.utc, kind="exam.priority", category="queue", exam_id=e.id,
                  message=f"{e.patient.pseudo_id} priority {old} → {body.priority} by {user.role.replace('_', ' ')}: {body.reason}")
        audit(db, user=user, action="exam.priority", entity_type="exam", entity_id=e.id,
              detail={"from": old, "to": body.priority, "reason": body.reason})
        db.commit()
        return exam_dict(e, now, True)


@router.post("/examinations/{exam_id}/cancel", tags=["examinations"])
def cancel_exam(exam_id: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.MANAGE_EXAMS))) -> dict:
    with ops_write():
        e = db.get(ExaminationOrder, exam_id)
        if e is None:
            raise NotFound("examination not found")
        if e.started:
            raise SafetyViolation("an exam that is in the room / scanning cannot be cancelled (active scan protection)")
        if e.status == "cancelled":
            raise Conflict("already cancelled")
        now = sim_now(db)
        e.status, e.cancelled_at = "cancelled", now.utc
        q = db.scalars(select(QueueEntry).where(QueueEntry.exam_id == e.id)).first()
        if q is not None:
            q.status = "removed"
        log_event(db, day=now.day, sim_at=now.utc, kind="exam.cancelled", category="queue", exam_id=e.id,
                  message=f"{e.patient.pseudo_id} {e.accession} cancelled by {user.role.replace('_', ' ')}")
        audit(db, user=user, action="exam.cancel", entity_type="exam", entity_id=e.id)
        db.commit()
        return exam_dict(e, now, True)


@router.post("/examinations/{exam_id}/prep/{kind}/complete", tags=["examinations"])
def complete_prep(exam_id: int, kind: str, db: Session = Depends(get_db), user: User = Depends(require(Perm.UPDATE_PREP))) -> dict:
    with ops_write():
        e = db.get(ExaminationOrder, exam_id)
        if e is None:
            raise NotFound("examination not found")
        task = next((t for t in e.prep_tasks if t.kind == kind), None)
        if task is None:
            raise NotFound(f"no {kind} task for this examination")
        if task.status == "done":
            raise Conflict("task already completed")
        if e.status not in ("arrived", "preparing", "ready"):
            raise Conflict(f"patient status is {e.status}; preparation can only be completed after arrival")
        now = sim_now(db)
        started = now.minutes(task.started_at) if task.started_at else now.minute
        task.status, task.completed_at, task.completed_by = "done", now.utc, user.id
        task.started_at = task.started_at or now.utc
        task.actual_min = round(max(0.0, now.minute - started), 3)
        e.active_prep_min = round((e.active_prep_min or 0) + task.actual_min, 3)
        if all(t.status in ("done", "waived") or not t.required for t in e.prep_tasks):
            e.status, e.ready_at = "ready", now.utc
        log_event(db, day=now.day, sim_at=now.utc, kind="prep.completed", category="prep", exam_id=e.id,
                  message=f"{e.patient.pseudo_id} {kind.replace('_', ' ')} completed by {user.role.replace('_', ' ')}")
        audit(db, user=user, action="prep.complete", entity_type="exam", entity_id=e.id, detail={"task": kind})
        db.commit()
        return exam_dict(e, now, True, detail=True)


__all__ = ["router", "or_"]
