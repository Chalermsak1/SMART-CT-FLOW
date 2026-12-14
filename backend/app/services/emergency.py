"""Emergency intake and routing proposals (Case 1 / Case 2). Commit only on human approval."""

from __future__ import annotations

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import catalog as C
from app.core.errors import Conflict, NotFound, SafetyViolation, ValidationFailed
from app.core.timeutil import clock
from app.models import EmergencyCase, ExaminationOrder, Hospital, SchedulePlan, User
from app.scheduler.emergency import analyse
from app.scheduler.state import build_state
from app.services.audit import audit
from app.services.clock import SimNow
from app.services.events import emit, log_event
from app.services.intake import attach_truth, create_exam, create_patient, next_code
from app.services.notifications import notify
from app.services.predictions import refresh_estimates
from app.services.schedule import create_plan, run_optimizer
from app.simulation.synthetic import sample_truth


def emergency_dict(case: EmergencyCase, now: SimNow) -> dict:
    ex = case.exam
    return {
        "id": case.id, "code": case.code, "type": case.emergency_type,
        "label": C.EMERGENCY_PROFILES[case.emergency_type]["label"], "status": case.status,
        "door": now.minutes(case.door_at), "door_clock": clock(now.minutes(case.door_at)),
        "case_type": case.case_type, "recommended_machine": case.recommended_machine_id,
        "proposed_plan_id": case.proposed_plan_id, "approved_plan_id": case.approved_plan_id,
        "predicted_door_to_ct": case.predicted_door_to_ct, "actual_door_to_ct": case.actual_door_to_ct,
        "analysis": case.analysis, "exam_id": case.exam_id, "accession": ex.accession if ex else None,
        "pseudo_id": case.patient.pseudo_id if case.patient else None,
        "protocol": ex.protocol_code if ex else None, "contrast": ex.contrast if ex else None,
        "exam_status": ex.status if ex else None, "machine_id": ex.assigned_machine_id if ex else None,
    }


def create_emergency(db: Session, *, user: User, emergency_type: str, now: SimNow, door_minute: float | None = None,
                     mobility: str = "stretcher", weight_kg: float = 75.0, isolation: bool = False,
                     note: str | None = None, force_machine: str | None = None) -> tuple[EmergencyCase, SchedulePlan]:
    if emergency_type not in C.EMERGENCY_PROFILES:
        raise ValidationFailed(f"unknown emergency type {emergency_type}")
    prof = C.EMERGENCY_PROFILES[emergency_type]
    door = now.minute if door_minute is None else door_minute
    if door > now.minute + 1e-6:
        raise ValidationFailed("door time cannot be in the future")
    receiving = db.scalars(select(Hospital).where(Hospital.role == "receiving")).first()
    if receiving is None:
        raise Conflict("receiving hospital not configured")
    patient = create_patient(db, hospital_id=receiving.id, category="ER", mobility=mobility, isolation=isolation,
                             weight_kg=weight_kg, egfr=None, egfr_recent=True, iv_in_situ=True,
                             clinical_note=(note or prof["label"]) + " (synthetic)")
    exam = create_exam(db, patient=patient, protocol=prof["protocol"], contrast=prof["contrast"], priority=1,
                       day=now.day, status="pending_approval", requested_at=now.at(door), is_emergency=True,
                       priority_set_by=user.id,
                       priority_reason=f"STAT — emergency triage by {user.role.replace('_', ' ')}")
    exam.arrived_at = now.at(door)
    rng = np.random.default_rng(10_000 + exam.id)
    attach_truth(db, exam, sample_truth(rng, protocol=prof["protocol"], contrast=prof["contrast"], mobility=mobility,
                                        category="ER", isolation=isolation, emergency_type=emergency_type))
    case = EmergencyCase(code=next_code(db, "er", "ER"), patient_id=patient.id, exam_id=exam.id,
                         emergency_type=emergency_type, door_at=now.at(door), status="received", created_by=user.id)
    case.exam, case.patient = exam, patient
    db.add(case)
    db.flush()
    refresh_estimates(exam, patient, emergency_type)
    log_event(db, day=now.day, sim_at=now.at(door), kind="emergency.received", category="emergency",
              exam_id=exam.id, message=f"{case.code} {prof['label']} at ED door ({patient.pseudo_id}) — routing analysis started",
              payload={"case_id": case.id})
    audit(db, user=user, action="emergency.create", entity_type="emergency_case", entity_id=case.id,
          detail={"type": emergency_type, "door": clock(door), "priority": 1})
    plan = preview(db, case=case, user=user, now=now, force_machine=force_machine)
    return case, plan


def preview(db: Session, *, case: EmergencyCase, user: User | None, now: SimNow,
            force_machine: str | None = None) -> SchedulePlan:
    if case.status not in ("received", "proposed", "rejected"):
        raise Conflict(f"{case.code} is {case.status}; routing can no longer be changed")
    if case.proposed_plan_id:
        old = db.get(SchedulePlan, case.proposed_plan_id)
        if old is not None and old.status == "proposed":
            old.status = "expired"
    state = build_state(db, now, include_exam_ids={case.exam_id})
    job = next((j for j in state.jobs if j.exam_id == case.exam_id), None)
    if job is None:
        raise NotFound(f"exam for {case.code} is not schedulable")
    if force_machine:
        if force_machine not in job.durations:
            raise SafetyViolation(f"{force_machine} is not compatible with {case.code}")
        job.fixed_machine = force_machine
    door = now.minutes(case.door_at)
    ahead = [j for j in state.jobs if j.is_emergency and j.exam_id != case.exam_id
             and (j.door_at if j.door_at is not None else now.minute) <= door]
    analysis = analyse(job, state.machines, now.minute, ahead=ahead)
    if analysis.recommended_machine is None:
        raise SafetyViolation("no compatible CT machine is available for this emergency", details=analysis.as_dict())
    sol = run_optimizer(state, analysis=analysis, emergency_exam_id=case.exam_id)
    placement = sol.by_exam()[case.exam_id]
    label = C.EMERGENCY_PROFILES[case.emergency_type]["label"]
    plan = create_plan(db, state=state, sol=sol, kind="emergency", user=user, emergency_case_id=case.id,
                       reason=f"{case.code} {label}: route to {placement.machine_id}"
                              + (" (manual override)" if force_machine else ""))
    a = analysis.as_dict()
    opt_d2ct = placement.scan_start - door
    chosen = next((o for o in analysis.options if o.machine_id == placement.machine_id), None)
    if placement.machine_id != analysis.recommended_machine and not force_machine:
        a["rationale"].append(f"optimizer (CP-SAT, whole queue) chose {placement.machine_id}: door-to-CT {opt_d2ct:.1f} min "
                              f"vs analysis pick {analysis.recommended_machine}")
    elif chosen is not None and abs(opt_d2ct - chosen.door_to_ct_p50) > 2.0:
        a["rationale"].append(f"optimizer (CP-SAT, whole queue) places it at {clock(placement.start)} on {placement.machine_id}: "
                              f"door-to-CT {opt_d2ct:.1f} min (analysis P50 {chosen.door_to_ct_p50:.1f})")
    a["optimizer_machine"] = placement.machine_id
    a["optimizer_room_in"] = round(placement.start, 2)
    a["optimizer_scan_start"] = round(placement.scan_start, 2)
    a["agrees_with_analysis"] = placement.machine_id == analysis.recommended_machine
    a["forced_machine"] = force_machine
    case.status, case.proposed_plan_id, case.case_type = "proposed", plan.id, analysis.case_type
    case.recommended_machine_id = placement.machine_id
    case.predicted_door_to_ct = round(placement.scan_start - door, 2)
    case.analysis = a
    notify(db, kind="emergency.awaiting_approval", audience="staff", severity="critical",
           title=f"{case.code} {label}: approve routing to {placement.machine_id}",
           body=(f"Door-to-CT estimate {case.predicted_door_to_ct:.1f} min ({analysis.case_type.replace('case', 'Case ')}). "
                 f"{plan.changes.get('affected_count', 0)} queued patients re-timed, avg delay "
                 f"{plan.changes.get('avg_delay_min', 0):.1f} min. Human approval required."),
           dedup_key=f"em-approve:{case.id}:{plan.id}", sim_at=now.utc, exam_id=case.exam_id,
           payload={"plan_id": plan.id, "case_id": case.id})
    log_event(db, day=now.day, sim_at=now.utc, kind="emergency.proposed", category="emergency",
              machine_id=placement.machine_id, exam_id=case.exam_id,
              message=(f"{case.code}: {analysis.case_type.replace('case', 'Case ')} — optimizer proposes "
                       f"{placement.machine_id}, door-to-CT {case.predicted_door_to_ct:.1f} min (awaiting approval)"),
              payload={"plan_id": plan.id})
    emit(db, {"type": "emergency.proposed", "data": emergency_dict(case, now)})
    return plan
