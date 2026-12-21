"""Live queue projection and the operations snapshot (REST + WebSocket payload)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import catalog as C
from app.core.timeutil import clock, ensure_utc, to_local_iso
from app.integrations.dicom import server as dicom_server
from app.models import (
    CTMachine, EmergencyCase, ExaminationOrder, Hospital, Notification, OperationalEvent, PerformedProcedureStep,
    QueueEntry, SchedulePlan, SimState, TransferCase,
)
from app.scheduler.state import OpsState, build_state
from app.scheduler.types import push_past_down
from app.services.analytics import kpis, load_day
from app.services.clock import SimNow
from app.services.events import event_dict
from app.services.modality import release_info
from app.services.schedule import get_head

PROTOCOL_LABEL = {k: v["name"] for k, v in C.PROTOCOLS.items()}


def project_queue(db: Session, now: SimNow, state: OpsState | None = None) -> OpsState:
    """Re-time waiting entries from current machine availability and predicted durations (P50)."""
    state = state or build_state(db, now)
    jobs = {j.exam_id: j for j in state.jobs}
    entries = db.scalars(select(QueueEntry).where(QueueEntry.status == "waiting")).all()
    by_m: dict[str, list[QueueEntry]] = {}
    for q in entries:
        by_m.setdefault(q.machine_id, []).append(q)
    for m, es in by_m.items():
        ms = state.machines.get(m)
        if ms is None:
            continue
        es.sort(key=lambda q: (not jobs[q.exam_id].is_emergency if q.exam_id in jobs else True, q.position))
        free = max(now.minute, ms.available_at)
        lp, lc = ms.last_protocol, ms.last_contrast
        for q in es:
            j = jobs.get(q.exam_id)
            if j is None or m not in j.durations:
                continue
            d = j.durations[m].p50
            co = C.changeover_min(ms.spec, lp, lc, j.protocol, j.contrast)
            start = push_past_down(max(free + co, j.release_on(m)), d, ms.down_windows)
            q.projected_start_at, q.projected_end_at = now.at(start), now.at(start + d)
            free, lp, lc = start + d, j.protocol, j.contrast
    return state


def _exam_brief(e: ExaminationOrder, now: SimNow) -> dict:
    p = e.patient
    m = now.minutes
    return {
        "exam_id": e.id, "accession": e.accession, "pseudo_id": p.pseudo_id, "category": e.category,
        "protocol": e.protocol_code, "protocol_label": PROTOCOL_LABEL[e.protocol_code], "contrast": e.contrast,
        "mobility": p.mobility, "isolation": p.isolation, "priority": e.priority, "is_emergency": e.is_emergency,
        "status": e.status, "machine_id": e.assigned_machine_id, "preferred_lane": e.preferred_lane,
        "arrived": m(e.arrived_at), "ready": m(e.ready_at), "room_in": m(e.room_in_at), "scan_start": m(e.scan_start_at),
        "scan_end": m(e.scan_end_at), "room_out": m(e.room_out_at), "expected_arrival": m(e.expected_arrival_at),
        "appointment": m(e.appointment_at), "est_p50": e.est_p50, "est_p80": e.est_p80, "est_p90": e.est_p90,
        "rerouted": e.rerouted_count > 0,
        "tasks": [{"kind": t.kind, "status": t.status, "required": t.required, "bay": t.bay, "est_min": t.est_min,
                   "started": m(t.started_at), "completed": m(t.completed_at)} for t in e.prep_tasks],
    }


def _empty_kpis() -> dict:
    return {
        "total_scheduled": 0, "completed": 0, "remaining": 0, "in_progress": 0,
        "emergencies_total": 0, "emergencies_completed": 0, "emergencies_pending_approval": 0,
        "avg_wait_min": 0.0, "p90_wait_min": 0.0, "avg_door_to_ct_min": None,
        "utilization": {}, "throughput_per_hour": 0.0, "bottleneck": None, "est_finish": None,
    }


def scope_snapshot_for_referring(data: dict, referring_hospital_id: int) -> dict:
    """Filter an in-memory department snapshot down to one referring hospital's own referrals (PDPA minimum-necessary)."""
    own_transfers = [tr for tr in data.get("transfers", []) if (tr.get("referring") or {}).get("id") == referring_hospital_id]
    own_tr_ids = {tr["id"] for tr in own_transfers}
    own_exam_ids = {tr["exam_id"] for tr in own_transfers if tr.get("exam_id") is not None}
    own_events = [
        ev for ev in data.get("events", [])
        if ev.get("category") == "transfer" and (
            (ev.get("payload") or {}).get("transfer_id") in own_tr_ids or ev.get("exam_id") in own_exam_ids
        )
    ]
    return {
        "scope": "referring",
        "clock": data["clock"],
        "schedule": {"active_version": data["schedule"]["active_version"], "active_plan_id": None, "pending": []},
        "machines": [],
        "queue": {},
        "prep": {"bays": [], "upcoming": []},
        "transfers": own_transfers,
        "emergencies": [],
        "kpis": _empty_kpis(),
        "events": own_events,
        "notifications": {"unread_by_audience": {}},
        "dicom": None,
    }


def snapshot(db: Session, now: SimNow, *, events_limit: int = 40, project: bool = True, clinical: bool = True,
             referring_hospital_id: int | None = None) -> dict:
    st = db.get(SimState, 1)
    m = now.minutes
    t = now.minute
    clock_info = {
        "service_day": now.day.isoformat(), "minute": round(t, 3), "label": clock(t),
        "iso": to_local_iso(now.utc), "running": bool(st.running) if st else False,
        "speed": st.speed if st else 0, "scenario": st.scenario if st else None,
        "seed": st.seed if st else None, "lane_assist": st.lane_assist if st else True,
        "timezone": "Asia/Bangkok",
    }
    head = get_head(db, now.day)
    if referring_hospital_id is not None:
        hospitals = {h.id: h for h in db.scalars(select(Hospital)).all()}
        tr_rows = db.scalars(
            select(TransferCase)
            .where(TransferCase.referring_hospital_id == referring_hospital_id)
            .order_by(TransferCase.requested_at)
        ).all()
        transfers = [transfer_dict(tr, now, hospitals) for tr in tr_rows if tr.requested_at and m(tr.requested_at) >= 0]
        if not clinical:
            for tr in transfers:
                tr["clinical_summary"] = None
        own_tr_ids = {tr["id"] for tr in transfers}
        own_exam_ids = {tr["exam_id"] for tr in transfers if tr.get("exam_id") is not None}
        raw_events = db.scalars(
            select(OperationalEvent)
            .where(OperationalEvent.service_day == now.day, OperationalEvent.category == "transfer")
            .order_by(OperationalEvent.sim_at.desc(), OperationalEvent.id.desc())
            .limit(max(events_limit * 3, 60))
        ).all()
        own_events = [
            event_dict(ev) for ev in raw_events
            if (ev.payload or {}).get("transfer_id") in own_tr_ids or ev.exam_id in own_exam_ids
        ][:events_limit]
        own_unread = 0
        if own_tr_ids:
            own_unread = db.scalar(
                select(func.count()).select_from(Notification).where(
                    Notification.audience == "transfer",
                    Notification.transfer_id.in_(own_tr_ids),
                    Notification.read_at.is_(None),
                )
            ) or 0
        return {
            "scope": "referring",
            "clock": clock_info,
            "schedule": {"active_version": head.active_version, "active_plan_id": None, "pending": []},
            "machines": [],
            "queue": {},
            "prep": {"bays": [], "upcoming": []},
            "transfers": transfers,
            "emergencies": [],
            "kpis": _empty_kpis(),
            "events": own_events,
            "notifications": {"unread_by_audience": {"transfer": own_unread}},
            "dicom": None,
        }

    state = project_queue(db, now) if project else build_state(db, now)
    exams = load_day(db, now)
    by_id = {e.id: e for e in exams}
    queue = db.scalars(select(QueueEntry).order_by(QueueEntry.machine_id, QueueEntry.position)).all()
    qmap = {q.exam_id: q for q in queue}

    def qentry(q: QueueEntry) -> dict:
        e = by_id[q.exam_id]
        b = _exam_brief(e, now)
        ps = m(q.projected_start_at)
        b.update({"position": q.position, "queue_status": q.status, "lane_assist": q.lane_assist,
                  "planned_start": m(q.planned_start_at), "projected_start": ps, "projected_end": m(q.projected_end_at),
                  "wait_so_far": round(max(0.0, t - (b["arrived"] or t) - (e.active_prep_min or 0)), 2) if e.arrived_at else 0.0,
                  "plan_id": q.plan_id})
        return b

    queues: dict[str, list[dict]] = {}
    for q in queue:
        if q.status == "waiting" and q.exam_id in by_id:
            queues.setdefault(q.machine_id, []).append(qentry(q))
    for mid in queues:
        queues[mid].sort(key=lambda x: (not x["is_emergency"], x["projected_start"] if x["projected_start"] is not None else 9e9))

    machines = []
    unscheduled_rooms = set(db.scalars(select(PerformedProcedureStep.machine_id).where(
        PerformedProcedureStep.status == "IN PROGRESS", PerformedProcedureStep.unscheduled.is_(True),
        PerformedProcedureStep.released_at.is_(None))).all())
    for row in db.scalars(select(CTMachine).order_by(CTMachine.id)).all():
        ms = state.machines.get(row.id)
        cur = next((e for e in exams if e.assigned_machine_id == row.id and e.status in ("in_room", "scanning", "turnover")), None)
        phase = "down" if row.status != "available" and cur is None else (
            {"in_room": "positioning", "scanning": "scanning", "turnover": "turnover"}[cur.status] if cur else "idle")
        current = None
        if cur is not None:
            current = _exam_brief(cur, now)
            current.update({"predicted_room_ready": ms.available_at if ms else None,
                            "predicted_room_ready_p90": ms.available_p90 if ms else None,
                            "remaining_scan_min": ms.remaining_scan_p50 if ms else None,
                            "predicted_scan_end": (ms.available_at - (ms.remaining_total_p50 - ms.remaining_scan_p50)) if ms else None})
        q_m = queues.get(row.id, [])
        done = [e for e in exams if e.assigned_machine_id == row.id and e.status == "completed"]
        release = release_info(db, row, now)
        machines.append({
            "id": row.id, "name": row.name, "lane": row.lane, "status": row.status, "phase": phase,
            "row_version": row.row_version, "staff_ready": row.staff_ready, "down_reason": row.down_reason,
            "down_until": m(row.down_until), "current": current, "next": q_m[0] if q_m else None,
            "queue_length": len(q_m), "completed_today": len(done),
            "overflow_in": sum(1 for e in done if e.rerouted_count > 0) + sum(1 for x in q_m if x["lane_assist"]),
            "available_at": ms.available_at if ms else t, "available_p90": ms.available_p90 if ms else t,
            "speed_factor": row.speed_factor, "icu_capable": row.icu_capable,
            "scanner": {"ae_title": row.ae_title, "progress_source": row.progress_source,
                        "unscheduled_in_progress": row.id in unscheduled_rooms,
                        "release": release[0], "overdue_min": release[1]},
        })

    bays = []
    upcoming = []
    for e in exams:
        for task in e.prep_tasks:
            if task.uses_bay and task.status == "in_progress":
                bays.append({"bay": task.bay, "exam_id": e.id, "pseudo_id": e.patient.pseudo_id, "task": task.kind,
                             "started": m(task.started_at), "expected_end": (m(task.started_at) or t) + task.est_min})
        if e.status in ("arrived", "preparing", "ready", "scheduled") and not e.is_emergency:
            q = qmap.get(e.id)
            ps = m(q.projected_start_at) if q and q.status == "waiting" else None
            if e.status == "scheduled" and (e.expected_arrival_at is None or m(e.expected_arrival_at) > t + 30):
                continue
            upcoming.append({**_exam_brief(e, now), "projected_start": ps})
    upcoming.sort(key=lambda u: u["projected_start"] if u["projected_start"] is not None else 9e9)
    occupied = {b["bay"] for b in bays}
    for i in range(1, C.PREP_BAY_COUNT + 1):
        if i not in occupied:
            bays.append({"bay": i, "exam_id": None})
    bays.sort(key=lambda b: b["bay"] or 0)

    hospitals = {h.id: h for h in db.scalars(select(Hospital)).all()}
    transfers = [transfer_dict(tr, now, hospitals) for tr in db.scalars(
        select(TransferCase).order_by(TransferCase.requested_at)).all() if tr.requested_at and m(tr.requested_at) >= 0]
    if not clinical:
        for tr in transfers:
            tr["clinical_summary"] = None
    from app.services import department as D
    from app.services.emergency import emergency_brief

    dept = D.get(db)
    target, escalate = dept.door_to_ct_target_min, D.escalate_min(dept)
    ems = []
    for c in db.scalars(select(EmergencyCase).order_by(EmergencyCase.door_at)).all():
        e = by_id.get(c.exam_id)
        if e is None:
            continue
        ems.append(emergency_brief(c, e, now, target, escalate))
    pending = db.scalars(select(SchedulePlan).where(SchedulePlan.service_day == now.day,
                                                    SchedulePlan.status == "proposed").order_by(SchedulePlan.id)).all()
    events = db.scalars(select(OperationalEvent).where(OperationalEvent.service_day == now.day)
                        .order_by(OperationalEvent.sim_at.desc(), OperationalEvent.id.desc()).limit(events_limit)).all()
    unread = dict(db.execute(select(Notification.audience, func.count()).where(Notification.read_at.is_(None))
                             .group_by(Notification.audience)).all())
    est_finish = max([x["projected_end"] or 0 for xs in queues.values() for x in xs] +
                     [mm["available_at"] for mm in machines] + [t])
    k = kpis(db, now, exams)
    k["est_finish"] = round(est_finish, 2)
    return {
        "scope": "department",
        "clock": clock_info,
        "schedule": {"active_version": head.active_version, "active_plan_id": head.active_plan_id,
                     "pending": [{"id": p.id, "version": p.version, "kind": p.kind, "reason": p.reason,
                                  "emergency_case_id": p.emergency_case_id, "based_on_version": p.based_on_version,
                                  "affected": p.changes.get("affected_count", 0),
                                  "delayed_count": p.changes.get("delayed_count", 0),
                                  "avg_delay_min": p.changes.get("avg_delay_min", 0.0),
                                  "max_delay_min": p.changes.get("max_delay_min", 0.0),
                                  "moved_count": p.changes.get("moved_count", 0)} for p in pending]},
        "machines": machines,
        "queue": queues,
        "prep": {"bays": bays, "upcoming": upcoming[:12]},
        "transfers": transfers,
        "emergencies": ems,
        "kpis": k,
        "events": [event_dict(ev) for ev in events],
        "notifications": {"unread_by_audience": unread},
        "dicom": dicom_server.summary(),
    }


def transfer_dict(tr: TransferCase, now: SimNow, hospitals: dict[int, Hospital] | None = None) -> dict:
    m = now.minutes
    ref = hospitals.get(tr.referring_hospital_id) if hospitals else None
    rec = hospitals.get(tr.receiving_hospital_id) if hospitals else None
    timestamps: dict[str, dict] = {}
    for step, h_dt, r_dt in (
        ("requested", tr.requested_at, tr.requested_recorded_at),
        ("accepted", tr.accepted_at, tr.accepted_recorded_at),
        ("patient_ready", tr.patient_ready_at, tr.patient_ready_recorded_at),
        ("departed", tr.departed_at, tr.departed_recorded_at),
        ("arrived", tr.arrived_at, tr.arrived_recorded_at),
        ("ct_ready", tr.ct_ready_at, tr.ct_ready_recorded_at),
        ("cancelled", tr.cancelled_at, tr.cancelled_recorded_at),
    ):
        if h_dt is None:
            continue
        eff_r = r_dt or h_dt
        lag = round((ensure_utc(eff_r) - ensure_utc(h_dt)).total_seconds() / 60.0, 2)
        timestamps[step] = {
            "happened": m(h_dt),
            "happened_at": to_local_iso(h_dt),
            "recorded": m(eff_r),
            "recorded_at": to_local_iso(eff_r),
            "lag_min": lag,
        }
    return {
        "id": tr.id, "code": tr.code, "status": tr.status, "urgency": tr.urgency, "exam_id": tr.exam_id,
        "pseudo_id": tr.patient.pseudo_id if tr.patient else None,
        "protocol": tr.exam.protocol_code if tr.exam else None, "contrast": tr.exam.contrast if tr.exam else None,
        "priority": tr.exam.priority if tr.exam else None,
        "referring": {"id": ref.id, "code": ref.code, "name": ref.name, "x": ref.map_x, "y": ref.map_y} if ref else None,
        "receiving": {"id": rec.id, "code": rec.code, "name": rec.name, "x": rec.map_x, "y": rec.map_y} if rec else None,
        "requested": m(tr.requested_at), "accepted": m(tr.accepted_at),
        "accepting_physician": tr.accepting_physician, "acceptance_channel": tr.acceptance_channel,
        "accepted_by_id": tr.accepted_by,
        "planned_departure": m(tr.planned_departure_at),
        "patient_ready": m(tr.patient_ready_at),
        "departed": m(tr.departed_at), "arrived": m(tr.arrived_at), "ct_ready": m(tr.ct_ready_at),
        "cancelled": m(tr.cancelled_at), "cancel_reason": tr.cancel_reason,
        "manual_eta": m(tr.manual_eta_at), "manual_eta_note": tr.manual_eta_note,
        "timestamps": timestamps,
        "route": tr.route, "distance_km": tr.distance_km, "progress_km": round(tr.progress_km, 3),
        "remaining_km": round(max(0.0, tr.distance_km - tr.progress_km), 3), "position": tr.position,
        "speed_kmh": tr.speed_kmh, "traffic_delay_min": tr.traffic_delay_min,
        "eta": m(tr.predicted_arrival_at), "eta_low": m(tr.arrival_low_at), "eta_high": m(tr.arrival_high_at),
        "predicted_ct_ready": m(tr.predicted_ct_ready_at), "internal_prep_min": tr.internal_prep_min,
        "pre_registered": tr.pre_registered, "buffer_reserved": tr.buffer_reserved,
        "fhir_service_request_id": tr.fhir_service_request_id, "fhir_task_id": tr.fhir_task_id,
        "clinical_summary": tr.clinical_summary,
    }
