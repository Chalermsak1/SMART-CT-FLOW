"""Reference data + synthetic-day seeding for configurable scenarios.

Scenarios: normal, high_volume, uneven, emergency_case1, emergency_case2, multi_emergency,
delayed_transfer, machine_downtime, prealert, shadow. All patients, hospitals and events are synthetic.
"""

from __future__ import annotations

from datetime import date

import numpy as np
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core import catalog as C
from app.core.config import get_settings
from app.core.permissions import ROLE_PERMISSIONS, Role
from app.core.security import hash_password
from app.core.timeutil import clock, today_local, utcnow
from app.models import (
    AmbulanceEvent, CTMachine, CTProtocol, EmergencyCase, ExaminationOrder, Hospital, IdempotencyRecord,
    IntegrationMessage, MachineCapability, Notification, OperationalEvent, Patient, PerformedProcedureStep,
    PredictionResult, PreparationTask, QueueEntry, ReadinessFact, RoleDef, ScanSession, ScheduleApproval,
    ScheduleAssignment, ScheduleHead, SchedulePlan, ShadowResult, SimState, SimTruth, TransferCase, User,
)
from app.scheduler.heuristic import pack_day
from app.scheduler.state import OpsState, machine_specs
from app.scheduler.types import Job, JobDuration, MachineState
from app.services import department as D
from app.services import transfers as T
from app.services.clock import SimNow
from app.services.intake import attach_truth, create_exam, create_patient, next_code
from app.services.predictions import predict_exam, refresh_estimates
from app.simulation.synthetic import REFERRING, RECEIVING, generate_cohort, generate_transfer, make_profile

SEED_START_MIN = 7 * 60 + 30

SCENARIOS: dict[str, dict] = {
    "normal": {"n": 95, "description": "Normal operations: 95 patients, 2 morning emergencies, 5 transfers"},
    "high_volume": {"n": 120, "description": "High patient volume: 120 scheduled patients"},
    "uneven": {"n": 95, "contrast_bias": 0.3,
               "description": "Uneven workload: contrast-heavy cohort overloads the complex lane (CT-2)"},
    "emergency_case1": {"n": 95, "live": [{"offset": 0.5, "action": "emergency", "args": {"type": "stroke"},
                                           "condition": "case1", "max_wait": 60}],
                        "description": "Emergency Case 1: stroke arrives when one room frees clearly earlier"},
    "emergency_case2": {"n": 95, "live": [{"offset": 0.5, "action": "emergency", "args": {"type": "stroke"},
                                           "condition": "case2", "max_wait": 90}],
                        "description": "Emergency Case 2: stroke arrives while both rooms finish at similar times"},
    "multi_emergency": {"n": 95, "live": [
        {"offset": 1, "action": "emergency", "args": {"type": "stroke"}},
        {"offset": 3, "action": "emergency", "args": {"type": "trauma"}},
        {"offset": 7, "action": "emergency", "args": {"type": "pulmonary_embolism"}}],
        "description": "Multiple emergencies within minutes (each needs approval)"},
    "delayed_transfer": {"n": 95, "live": [
        {"offset": 0.5, "action": "transfer", "auto_accept": True,
         "args": {"referring_code": "HOSP-C", "protocol": "cta", "contrast": True, "urgency": "urgent",
                  "departure_in_min": 1.0, "force_delay": 18.0, "clinical_summary": "Suspected aortic dissection — stable (synthetic)"}}],
        "description": "Delayed transfer: ambulance hits an 18-min traffic hold; ETA updates and notifications"},
    "machine_downtime": {"n": 95, "live": [
        {"offset": 2, "action": "machine_status",
         "args": {"machine_id": "CT-1", "status": "down", "reason": "Tube cooling fault (simulated)", "minutes": 40}},
        {"offset": 42, "action": "machine_status", "args": {"machine_id": "CT-1", "status": "available"}}],
        "description": "CT-1 down for ~40 minutes; downtime re-optimisation proposed for approval"},
    "prealert": {"n": 95, "live": [
        {"offset": 0.5, "action": "emergency",
         "args": {"type": "stroke", "eta_min": 15.0, "source": "ems", "iv_in_situ": False, "egfr_available": False}}],
        "description": "Ambulance pre-alert: suspected stroke announced 15 min before arrival, IV line still needed"},
    "shadow": {"n": 95, "description": "Normal day for Shadow Mode comparisons"},
}
HISTORY_EMERGENCIES = [(9 * 60 + 42, "trauma"), (11 * 60 + 18, "stroke")]

USERS = [
    ("admin", "Admin (synthetic)", Role.ADMIN, "HOSP-B"),
    ("radiologist", "Dr. Radiologist (synthetic)", Role.RADIOLOGIST, "HOSP-B"),
    ("radtech", "Chief Radiographer (synthetic)", Role.RADIOLOGIC_TECHNOLOGIST, "HOSP-B"),
    ("nurse", "CT Nurse (synthetic)", Role.NURSE, "HOSP-B"),
    ("er.staff", "ER Physician (synthetic)", Role.ER_STAFF, "HOSP-B"),
    ("coordinator.b", "Transfer Coordinator B (synthetic)", Role.TRANSFER_COORDINATOR, "HOSP-B"),
    ("coordinator.a", "Transfer Coordinator A (synthetic)", Role.TRANSFER_COORDINATOR, "HOSP-A"),
    ("analyst", "Operations Analyst (synthetic)", Role.ANALYST, "HOSP-B"),
]
ROLE_DESCRIPTIONS = {
    Role.ADMIN: "Full administrative access", Role.RADIOLOGIST: "Clinical priority decisions and approvals",
    Role.RADIOLOGIC_TECHNOLOGIST: "CT operations, queue control and schedule approval",
    Role.NURSE: "Preparation and patient readiness", Role.ER_STAFF: "Emergency intake",
    Role.TRANSFER_COORDINATOR: "Inter-hospital transfer coordination",
    Role.ANALYST: "Analytics and Shadow Mode (pseudonymised, no clinical fields)",
}


def seed_reference(db: Session) -> None:
    """Idempotent reference data: roles, hospitals, users, protocols, machines, capabilities."""
    s = get_settings()
    for role, perms in ROLE_PERMISSIONS.items():
        row = db.get(RoleDef, role.value)
        if row is None:
            db.add(RoleDef(name=role.value, description=ROLE_DESCRIPTIONS[role], permissions=sorted(p.value for p in perms)))
        else:
            row.permissions = sorted(p.value for p in perms)
    if db.scalars(select(Hospital).where(Hospital.code == RECEIVING["code"])).first() is None:
        db.add(Hospital(code=RECEIVING["code"], name=RECEIVING["name"], role="receiving", map_x=RECEIVING["x"],
                        map_y=RECEIVING["y"], fhir_base_url="/fhir/r4"))
    for h in REFERRING:
        if db.scalars(select(Hospital).where(Hospital.code == h["code"])).first() is None:
            db.add(Hospital(code=h["code"], name=h["name"], role="referring", map_x=h["x"], map_y=h["y"]))
    db.flush()
    hosp = {h.code: h.id for h in db.scalars(select(Hospital)).all()}
    for username, full, role, hcode in USERS:
        if db.scalars(select(User).where(User.username == username)).first() is None:
            db.add(User(username=username, full_name=full, role=role.value, password_hash=hash_password(s.demo_password),
                        hospital_id=hosp[hcode]))
    for code, p in C.PROTOCOLS.items():
        if db.get(CTProtocol, code) is None:
            db.add(CTProtocol(code=code, **p))
    db.flush()
    for m in C.MACHINES:
        if db.get(CTMachine, m["id"]) is None:
            db.add(CTMachine(**m, status="available"))
    db.flush()
    for mid, caps in C.CAPABILITIES.items():
        for proto, (sup, con, extra, pref) in caps.items():
            exists = db.scalars(select(MachineCapability).where(MachineCapability.machine_id == mid,
                                                                MachineCapability.protocol_code == proto)).first()
            if exists is None:
                db.add(MachineCapability(machine_id=mid, protocol_code=proto, supported=sup, contrast_supported=con,
                                         setup_extra_min=extra, preferred=pref))
    db.flush()


def wipe_operational(db: Session) -> None:
    """Discard the synthetic operational day (audit logs, users and model registry are kept)."""
    db.execute(update(EmergencyCase).values(proposed_plan_id=None, approved_plan_id=None))
    db.execute(update(ScheduleHead).values(active_plan_id=None))
    db.execute(update(SchedulePlan).values(emergency_case_id=None, parent_plan_id=None, rollback_of_plan_id=None)
               .execution_options(synchronize_session=False))
    for model in (ScheduleApproval, ScheduleAssignment, QueueEntry, ShadowResult, SchedulePlan, ScheduleHead,
                  EmergencyCase, PredictionResult, Notification, OperationalEvent, AmbulanceEvent, IntegrationMessage,
                  IdempotencyRecord, TransferCase, PerformedProcedureStep, ScanSession, PreparationTask, SimTruth,
                  ExaminationOrder, ReadinessFact, Patient):
        db.execute(delete(model).execution_options(synchronize_session=False))
    db.flush()
    db.expire_all()


def _lead(exam: ExaminationOrder) -> float:
    total = sum(t.est_min + (C.BAY_OVERHEAD_MIN if t.uses_bay else 0.0) for t in exam.prep_tasks)
    return total + (6.0 if exam.category == "OPD" else 3.0)


def reset_day(db: Session, *, scenario: str = "normal", seed: int | None = None, n_patients: int | None = None,
              start_minute: float | None = None, day: date | None = None, running: bool | None = None) -> dict:
    from app.models import User
    from app.services import schedule as S
    from app.simulation.engine import engine

    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario}; choose from {sorted(SCENARIOS)}")
    s = get_settings()
    cfg = SCENARIOS[scenario]
    seed = s.cohort_seed if seed is None else seed
    n = n_patients or cfg.get("n", s.daily_patients)
    start = s.sim_start_min if start_minute is None else start_minute
    day = day or today_local()
    seed_reference(db)
    wipe_operational(db)
    # A reset day is a pure function of (scenario, seed, size, start): drop calibration learned from the previous
    # (now wiped) history; the engine refits it from this day's completions as they happen.
    from app.ai.duration import registry

    registry.set_calibration({}, {})
    engine.reset_learning()
    st = db.get(SimState, 1)
    if st is None:
        st = SimState(id=1, service_day=day, sim_minute=SEED_START_MIN)
        db.add(st)
    st.service_day, st.sim_minute, st.running, st.scenario = day, SEED_START_MIN, False, scenario
    st.seed, st.n_patients, st.speed, st.counters, st.script = seed, n, s.sim_speed, {}, []
    st.lane_assist = True
    db.flush()
    now = SimNow(day, SEED_START_MIN)
    hosp = {h.code: h for h in db.scalars(select(Hospital)).all()}
    receiving = hosp[RECEIVING["code"]]
    radtech = db.scalars(select(User).where(User.username == "radtech")).first()
    radiologist = db.scalars(select(User).where(User.username == "radiologist")).first()
    coord_b = db.scalars(select(User).where(User.username == "coordinator.b")).first()
    for mrow in db.scalars(select(CTMachine)).all():
        mrow.status, mrow.down_reason, mrow.down_since, mrow.down_until = "available", None, None, None
        mrow.progress_source = "simulation"  # a reset day is fully simulated; rooms are switched to scanners after

    cohort = generate_cohort(n, seed, contrast_bias=cfg.get("contrast_bias", 0.0))
    # Anchor transfer: en route at the start of the live demo, with a scripted traffic hold.
    transfers_in = [ex for ex in cohort if ex.transfer]
    if transfers_in:
        rng = np.random.default_rng(seed + 99)
        anchor = transfers_in[-1]
        anchor.transfer = generate_transfer(rng, len(transfers_in), request_at=start - 35.0, referring=REFERRING[0])
        anchor.transfer.profile = make_profile(rng, anchor.transfer.distance_km, force_delay=6.5)
        anchor.transfer.profile["events"][0]["at_km"] = round(anchor.transfer.distance_km * 0.42, 2)
    exams: list[tuple[ExaminationOrder, object]] = []
    for ex in cohort:
        p = ex.patient
        h = receiving if not ex.transfer else hosp[ex.transfer.referring_code]
        pat = create_patient(db, hospital_id=h.id, category=p.category, mobility=p.mobility, isolation=p.isolation,
                             age_band=p.age_band, sex=p.sex, weight_kg=p.weight_kg, egfr=p.egfr,
                             egfr_recent=p.egfr_recent, contrast_allergy=p.contrast_allergy, iv_in_situ=p.iv_in_situ,
                             prior_room_min=p.prior_room_min, clinical_note=p.clinical_note, pseudo_id=p.pseudo_id)
        exam = create_exam(db, patient=pat, protocol=ex.protocol, contrast=ex.contrast, priority=ex.priority, day=day,
                           status="scheduled", requested_at=now.at(SEED_START_MIN - 60),
                           priority_set_by=(radiologist.id if radiologist and ex.priority < 3 else None),
                           priority_reason=("Clinician-triaged priority (synthetic seed)" if ex.priority < 3 else None))
        attach_truth(db, exam, ex.truth)
        exams.append((exam, ex))
        if ex.transfer:
            st_ = ex.transfer
            st_.code = next_code(db, "tr", "TR")  # keep the live code counter in step with seeded transfers
            req_dt = now.at(min(SEED_START_MIN, st_.request_at))
            tr = TransferCase(code=st_.code, patient_id=pat.id, exam_id=exam.id, referring_hospital_id=h.id,
                              receiving_hospital_id=receiving.id, status="accepted", urgency="semi_urgent",
                              clinical_summary=p.clinical_note, requested_at=req_dt, requested_recorded_at=req_dt,
                              accepted_at=req_dt, accepted_recorded_at=req_dt,
                              accepted_by=coord_b.id if coord_b else None,
                              accepting_physician="Dr. Somchai (synthetic)", acceptance_channel="phone",
                              planned_departure_at=now.at(st_.planned_departure), route=st_.route,
                              distance_km=st_.distance_km, position=list(st_.route[0]), pre_registered=True,
                              sim_profile=st_.profile, fhir_service_request_id=f"sr-{st_.code.lower()}",
                              fhir_task_id=f"task-{st_.code.lower()}")
            tr.patient, tr.exam = pat, exam
            db.add(tr)
            db.flush()
            T.update_eta(db, tr, now, notify_change=False)
        refresh_estimates(exam, pat)
    db.flush()

    # Baseline (booking) plan: predicted-duration packing across both lanes from the department's opening hour,
    # aiming to finish half an hour before closing (settings), then human approval.
    hours = D.get(db)
    opening, target_end = hours.opening_min, hours.closing_min - 30.0
    specs = machine_specs(db)
    machines = {m: MachineState(spec=sp, available_at=opening, available_p90=opening) for m, sp in specs.items()}
    jobs = []
    for exam, ex in exams:
        pat = exam.patient
        release = float(opening)
        if ex.transfer:
            tr = db.scalars(select(TransferCase).where(TransferCase.exam_id == exam.id)).first()
            release = max(release, now.minutes(tr.predicted_ct_ready_at) + 3.0)
        durs = {}
        for mid, sp in specs.items():
            ok, _ = C.compatibility(sp, protocol=exam.protocol_code, contrast=exam.contrast, category=pat.category,
                                    mobility=pat.mobility, weight_kg=C.planning_weight(pat.weight_kg))
            if ok:
                pr = predict_exam(exam, pat, mid)
                durs[mid] = JobDuration(pr.p50, pr.p50, pr.p90, pr.phases.get("pre_scan", {}).get("p50", 0))
        jobs.append(Job(exam_id=exam.id, label=pat.pseudo_id, protocol=exam.protocol_code, contrast=exam.contrast,
                        priority=exam.priority, category=pat.category, mobility=pat.mobility, isolation=pat.isolation,
                        weight_kg=C.planning_weight(pat.weight_kg), release=release, durations=durs,
                        preferred_machine=C.lane_machine(exam.preferred_lane),
                        lane_rooms=C.lane_rooms(specs, exam.preferred_lane)))
    sol, slack = pack_day(jobs, machines, opening, target_end=target_end)  # planned room time = P50 x slack
    sol.status = "BASELINE_GREEDY"
    end = max((p.end for p in sol.placements), default=opening)
    overrun = (f"; the list does not fit by {clock(target_end)}: the plan ends at {clock(end)}, so move patients "
               f"or extend the session") if end > target_end + 1e-6 else ""
    state = OpsState(now=now, machines=machines, jobs=jobs, exams={e.id: e for e, _ in exams}, specs=specs,
                     op_start=opening, op_end=hours.closing_min)
    plan = S.create_plan(db, state=state, sol=sol, kind="baseline", user=radtech,
                         reason=f"Baseline booking plan — {n} synthetic patients, predicted-duration packing "
                                f"(P50 x {slack:.2f}){overrun}")
    S.approve(db, plan_id=plan.id, user=radtech, expected_version=0, now=now,
              comment="Baseline booking approved (synthetic seed)")
    for exam, ex in exams:
        a = next(a for a in plan.assignments if a.exam_id == exam.id)
        exam.appointment_at = a.planned_start_at
        if not ex.transfer:
            exam.expected_arrival_at = now.at(now.minutes(a.planned_start_at) - _lead(exam))
    db.flush()

    script = [{"at": float(at), "action": "emergency", "args": {"type": et}, "auto_approve": True, "history": True}
              for at, et in HISTORY_EMERGENCIES if at < start]
    for item in cfg.get("live", []):
        script.append({**{k: v for k, v in item.items() if k != "offset"}, "at": float(start + item["offset"])})
    st.script = script
    db.commit()
    # Fast-forward the synthetic morning so the live demo starts mid-day with history.
    t = SEED_START_MIN
    while t < start - 1e-9:
        chunk = min(60.0, start - t)
        engine.advance(db, chunk, step=1.0, notify_live=False)
        db.commit()
        t += chunk
    # Historical notifications generated while seeding the morning stay in history, already delivered,
    # and historical patient notices / older morning staff notices are marked read so a fresh shift
    # does not open with dozens of stale unread backlog items or a storm of pop-up toasts.
    settled_at = utcnow()
    db.execute(update(Notification).where(Notification.status.in_(("queued", "retrying")))
               .values(status="delivered", delivered_at=settled_at, next_attempt_at=None))
    db.execute(update(Notification).where(Notification.read_at.is_(None), Notification.audience.in_(("opd", "ipd")))
               .values(read_at=settled_at))
    cutoff = SimNow(day, max(SEED_START_MIN, start - 20.0)).utc
    db.execute(update(Notification).where(Notification.read_at.is_(None), Notification.sim_at.is_not(None),
                                          Notification.sim_at < cutoff)
               .values(read_at=settled_at))
    st = db.get(SimState, 1)
    st.running = s.sim_autostart if running is None else running
    db.commit()
    return {"scenario": scenario, "description": cfg["description"], "service_day": day.isoformat(), "seed": seed,
            "patients": n, "sim_minute": st.sim_minute, "baseline_plan_version": plan.version}
