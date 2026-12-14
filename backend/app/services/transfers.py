"""Inter-hospital transfers between the simulated Hospital A (referring) and Hospital B (receiving).

GPS, traffic and hospital messaging are simulated. FHIR resources are exchanged
through an in-process mock network and validated structurally.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.eta import internal_prep, point_at, predict_eta
from app.core import catalog as C
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.timeutil import clock
from app.integrations.fhir import mapping as F
from app.integrations.fhir.validator import validate_resource
from app.models import AmbulanceEvent, Hospital, IntegrationMessage, PredictionResult, TransferCase, User
from app.services.audit import audit
from app.services.clock import SimNow
from app.services.events import emit, log_event
from app.services.intake import attach_truth, create_exam, create_patient, next_code
from app.services.notifications import notify
from app.services.predictions import refresh_estimates
from app.simulation.synthetic import RECEIVING, make_profile, make_route, sample_truth

ETA_NOTIFY_SHIFT_MIN = 3.0
INCOMING_NOTIFY_MIN = 20.0
TRANSITIONS = {
    "requested": {"accepted", "cancelled"},
    "accepted": {"patient_ready", "departed", "cancelled"},
    "patient_ready": {"departed", "cancelled"},
    "departed": {"arrived"},
    "arrived": {"ct_ready"},
    "ct_ready": {"scanned"},
}


def _hosp(db: Session, code: str | None = None, role: str | None = None) -> Hospital:
    q = select(Hospital)
    if code:
        q = q.where(Hospital.code == code)
    if role:
        q = q.where(Hospital.role == role)
    h = db.scalars(q).first()
    if h is None:
        raise NotFound(f"hospital {code or role} not found")
    return h


def _transition(tr: TransferCase, new: str) -> None:
    if new not in TRANSITIONS.get(tr.status, set()):
        raise Conflict(f"transfer {tr.code} cannot go from {tr.status} to {new}")
    tr.status = new


def _record_fhir(db: Session, resource: dict, *, direction: str, frm: Hospital | None, to: Hospital | None,
                 transfer_id: int | None) -> IntegrationMessage:
    issues = validate_resource(resource)
    msg = IntegrationMessage(direction=direction, from_hospital_id=frm.id if frm else None,
                             to_hospital_id=to.id if to else None, resource_type=resource.get("resourceType", "?"),
                             logical_id=resource.get("id"), transfer_id=transfer_id, payload=resource,
                             valid=issues.ok, errors=issues.items)
    db.add(msg)
    return msg


def _sync_task(db: Session, tr: TransferCase) -> None:
    """Hospital B updates the shared FHIR Task; mirrored to Hospital A (mock network)."""
    ref = db.get(Hospital, tr.referring_hospital_id)
    rec = db.get(Hospital, tr.receiving_hospital_id)
    task = F.task_resource(tr, tr.patient, ref, rec)
    _record_fhir(db, task, direction="outbound", frm=rec, to=ref, transfer_id=tr.id)


def create_transfer(db: Session, *, user: User | None, now: SimNow, referring_code: str, protocol: str,
                    contrast: bool, mobility: str = "stretcher", urgency: str = "semi_urgent",
                    clinical_summary: str | None = None, weight_kg: float = 70.0, iv_in_situ: bool = False,
                    egfr: float | None = None, egfr_recent: bool = True, sex: str = "F", age_band: str = "60-69",
                    isolation: bool = False, departure_in_min: float = 25.0, pre_registered: bool = True,
                    pseudo_id: str | None = None, seed: int | None = None, force_delay: float | None = None,
                    via: str = "api") -> TransferCase:
    if protocol not in C.PROTOCOLS:
        raise ValidationFailed(f"unknown protocol {protocol}")
    if mobility not in ("ambulatory", "wheelchair", "stretcher", "icu"):
        raise ValidationFailed(f"unknown mobility {mobility}")
    ref = _hosp(db, code=referring_code)
    if ref.role != "referring":
        raise ValidationFailed(f"{referring_code} is not a referring hospital")
    rec = _hosp(db, role="receiving")
    patient = create_patient(db, hospital_id=ref.id, category="TRANSFER", mobility=mobility, isolation=isolation,
                             age_band=age_band, sex=sex, weight_kg=weight_kg, egfr=egfr, egfr_recent=egfr_recent,
                             iv_in_situ=iv_in_situ, clinical_note=clinical_summary, pseudo_id=pseudo_id)
    exam = create_exam(db, patient=patient, protocol=protocol, contrast=contrast, priority=2, day=now.day,
                       status="requested", requested_at=now.utc,
                       priority_set_by=user.id if user else None,
                       priority_reason="Urgent inter-hospital referral (accepted by receiving radiology)")
    rng = np.random.default_rng(seed if seed is not None else 50_000 + exam.id)
    attach_truth(db, exam, sample_truth(rng, protocol=protocol, contrast=exam.contrast, mobility=mobility,
                                        category="TRANSFER", isolation=isolation))
    route = make_route(rng, (ref.map_x, ref.map_y), (RECEIVING["x"], RECEIVING["y"]))
    dist = sum(float(np.hypot(b[0] - a[0], b[1] - a[1])) for a, b in zip(route, route[1:]))
    code = next_code(db, "tr", "TR")
    tr = TransferCase(code=code, patient_id=patient.id, exam_id=exam.id, referring_hospital_id=ref.id,
                      receiving_hospital_id=rec.id, status="requested", urgency=urgency,
                      clinical_summary=clinical_summary, requested_at=now.utc,
                      planned_departure_at=now.at(now.minute + departure_in_min), route=route,
                      distance_km=round(dist, 2), position=list(route[0]), pre_registered=pre_registered,
                      sim_profile=make_profile(rng, dist, force_delay=force_delay),
                      fhir_service_request_id=F.fhir_id("sr", code), fhir_task_id=F.fhir_id("task", code))
    tr.patient, tr.exam = patient, exam
    db.add(tr)
    db.flush()
    refresh_estimates(exam, patient)
    update_eta(db, tr, now, notify_change=False)
    # Hospital A -> Hospital B referral bundle (mock network), validated on receipt.
    pat_res = F.patient_resource(patient, ref)
    sr = F.service_request(exam, patient, ref, rec, tr.fhir_service_request_id, clinical_summary)
    bundle = F.referral_bundle(patient=pat_res, service_request=sr, observations_=F.observations(patient, now.utc),
                               task=F.task_resource(tr, patient, ref, rec))
    _record_fhir(db, bundle, direction="inbound", frm=ref, to=rec, transfer_id=tr.id)
    log_event(db, day=now.day, sim_at=now.utc, kind="transfer.requested", category="transfer", exam_id=exam.id,
              message=f"{code} referral from {ref.name.split(' (')[0]} — {C.PROTOCOLS[protocol]['name']}"
                      f"{' +C' if exam.contrast else ''}, {dist:.1f} km (via {via})", payload={"transfer_id": tr.id})
    notify(db, kind="transfer.requested", audience="transfer", severity="info",
           title=f"{code}: referral request from {ref.code}",
           body=f"{patient.pseudo_id} · {C.PROTOCOLS[protocol]['name']} · urgency {urgency}. Review and accept.",
           dedup_key=f"tr-req:{tr.id}", sim_at=now.utc, transfer_id=tr.id, patient_id=patient.id)
    if user is not None:
        audit(db, user=user, action="transfer.create", entity_type="transfer", entity_id=tr.id,
              detail={"code": code, "referring": ref.code, "via": via})
    emit(db, {"type": "transfer.updated", "data": {"id": tr.id, "code": code, "status": tr.status}})
    return tr


def accept(db: Session, *, tr: TransferCase, user: User | None, now: SimNow):  # noqa: ANN201
    from app.services.schedule import propose  # local import (cycle)

    _transition(tr, "accepted")
    tr.accepted_at, tr.accepted_by = now.utc, user.id if user else None
    tr.exam.status = "scheduled"
    update_eta(db, tr, now, notify_change=False)
    _sync_task(db, tr)
    log_event(db, day=now.day, sim_at=now.utc, kind="transfer.accepted", category="transfer", exam_id=tr.exam_id,
              message=f"{tr.code} accepted by Hospital B — CT-ready predicted {clock(now.minutes(tr.predicted_ct_ready_at))}",
              payload={"transfer_id": tr.id})
    plan = propose(db, user=user, now=now, kind="transfer",
                   reason=f"Insert {tr.code} at predicted CT-ready {clock(now.minutes(tr.predicted_ct_ready_at))} (auto-buffer)")
    notify(db, kind="transfer.incoming", audience="staff", severity="info",
           title=f"Incoming transfer {tr.code} — schedule v{plan.version} awaiting approval",
           body=f"{tr.patient.pseudo_id} {C.PROTOCOLS[tr.exam.protocol_code]['name']}; ETA "
                f"{clock(now.minutes(tr.predicted_arrival_at))}, CT-ready {clock(now.minutes(tr.predicted_ct_ready_at))}.",
           dedup_key=f"tr-incoming-plan:{tr.id}", sim_at=now.utc, transfer_id=tr.id, payload={"plan_id": plan.id})
    if user is not None:
        audit(db, user=user, action="transfer.accept", entity_type="transfer", entity_id=tr.id,
              detail={"plan_id": plan.id})
    emit(db, {"type": "transfer.updated", "data": {"id": tr.id, "code": tr.code, "status": tr.status}})
    return plan


def mark_ready(db: Session, *, tr: TransferCase, user: User | None, now: SimNow) -> None:
    _transition(tr, "patient_ready")
    tr.patient_ready_at = now.utc
    _sync_task(db, tr)
    log_event(db, day=now.day, sim_at=now.utc, kind="transfer.patient_ready", category="transfer", exam_id=tr.exam_id,
              message=f"{tr.code}: patient ready for transport at referring hospital")


def depart(db: Session, *, tr: TransferCase, user: User | None, now: SimNow, at_minute: float | None = None) -> None:
    _transition(tr, "departed")
    t = now.minute if at_minute is None else at_minute
    tr.departed_at = now.at(t)
    tr.progress_km = 0.0
    tr.position = list(tr.route[0])
    db.add(AmbulanceEvent(transfer_id=tr.id, kind="departed", at=now.at(t), x=tr.position[0], y=tr.position[1],
                          progress_km=0.0, remaining_km=tr.distance_km))
    update_eta(db, tr, now, notify_change=False)
    _sync_task(db, tr)
    log_event(db, day=now.day, sim_at=now.at(t), kind="transfer.departed", category="transfer", exam_id=tr.exam_id,
              message=f"{tr.code} ambulance departed — ETA {clock(now.minutes(tr.predicted_arrival_at))} "
                      f"± {(now.minutes(tr.arrival_high_at) - now.minutes(tr.arrival_low_at)) / 2:.0f} min (simulated GPS)",
              payload={"transfer_id": tr.id})


def report_traffic(db: Session, *, tr: TransferCase, delay_min: float, now: SimNow, user: User | None,
                   label: str = "Traffic incident reported by crew (simulated)") -> None:
    if tr.status != "departed":
        raise Conflict(f"{tr.code} is not en route")
    if not 0 < delay_min <= 90:
        raise ValidationFailed("delay must be between 0 and 90 minutes")
    prof = dict(tr.sim_profile)
    events = list(prof.get("events", []))
    events.append({"at_km": round(tr.progress_km + 0.05, 3), "delay_min": delay_min, "label": label, "reported": True})
    prof["events"] = events
    tr.sim_profile = prof
    update_eta(db, tr, now)  # crew report updates the ETA (and notifies) immediately
    if user is not None:
        audit(db, user=user, action="transfer.traffic_reported", entity_type="transfer", entity_id=tr.id,
              detail={"delay_min": delay_min})


def observed_speed(db: Session, tr: TransferCase, now: SimNow, window: float = 6.0) -> float | None:
    pings = db.scalars(select(AmbulanceEvent).where(AmbulanceEvent.transfer_id == tr.id,
                                                    AmbulanceEvent.kind.in_(("gps", "departed")))
                       .order_by(AmbulanceEvent.at.desc()).limit(8)).all()
    recent = [p for p in pings if now.minutes(p.at) >= now.minute - window and p.progress_km is not None]
    if len(recent) < 2:
        return None
    a, b = recent[-1], recent[0]
    dt = now.minutes(b.at) - now.minutes(a.at)
    return (b.progress_km - a.progress_km) / dt if dt > 0.5 else None


def reported_delay_remaining(tr: TransferCase, now: SimNow) -> float:
    """Delay still ahead per the (simulated) crew telemetry: current hold + reported incidents not yet reached."""
    if tr.status != "departed" or tr.departed_at is None:
        return 0.0
    from app.simulation.synthetic import truth_km_at

    km, _v, held = truth_km_at(tr.sim_profile, tr.distance_km, now.minute - now.minutes(tr.departed_at))
    ahead = sum(ev["delay_min"] for ev in tr.sim_profile.get("events", [])
                if ev.get("reported") and ev["at_km"] > km + 1e-6)
    return held + ahead


def eta_for(db: Session, tr: TransferCase, now: SimNow):  # noqa: ANN201
    """Single source of truth for transfer ETA / CT-ready (used by the engine, API and notifications)."""
    prep = internal_prep(pre_registered=tr.pre_registered, contrast=tr.exam.contrast if tr.exam else False,
                         iv_in_situ=tr.patient.iv_in_situ if tr.patient else False)
    return predict_eta(now=now.minute, distance_km=tr.distance_km, progress_km=tr.progress_km,
                       departed_at=now.minutes(tr.departed_at), planned_departure=now.minutes(tr.planned_departure_at),
                       arrived_at=now.minutes(tr.arrived_at), observed_speed_km_per_min=observed_speed(db, tr, now),
                       reported_delay_remaining_min=reported_delay_remaining(tr, now), prep=prep)


def update_eta(db: Session, tr: TransferCase, now: SimNow, *, notify_change: bool = True) -> dict:
    eta = eta_for(db, tr, now)
    prep = eta.prep
    old = now.minutes(tr.predicted_arrival_at)
    tr.predicted_arrival_at = now.at(eta.arrival_p50)
    tr.arrival_low_at, tr.arrival_high_at = now.at(eta.arrival_low), now.at(eta.arrival_high)
    tr.predicted_ct_ready_at = now.at(eta.ct_ready_p50)
    tr.internal_prep_min = round(prep.total, 2)
    shift = (eta.arrival_p50 - old) if old is not None else 0.0
    if notify_change and old is not None and abs(shift) >= ETA_NOTIFY_SHIFT_MIN and tr.status == "departed":
        db.add(AmbulanceEvent(transfer_id=tr.id, kind="eta_update", at=now.utc, x=tr.position[0] if tr.position else None,
                              y=tr.position[1] if tr.position else None, progress_km=tr.progress_km,
                              remaining_km=eta.remaining_km, eta_at=tr.predicted_arrival_at, eta_low_at=tr.arrival_low_at,
                              eta_high_at=tr.arrival_high_at, delay_min=round(shift, 2)))
        db.add(PredictionResult(kind="eta", transfer_id=tr.id, model_label="eta-blend-1.0", sim_at=now.utc,
                                inputs={"remaining_km": eta.remaining_km, "speed": eta.speed_used_km_per_min},
                                p50=eta.arrival_p50, p80=eta.arrival_p50 + 0.8 * (eta.arrival_high - eta.arrival_p50),
                                p90=eta.arrival_high, uncertainty=eta.arrival_high - eta.arrival_low))
        word = "delayed" if shift > 0 else "earlier"
        for aud in ("transfer", "staff"):
            notify(db, kind="transfer.eta_changed", audience=aud, severity="warning" if shift > 0 else "info",
                   title=f"{tr.code} ETA {word} by {abs(shift):.0f} min",
                   body=f"New arrival {clock(eta.arrival_p50)} (window {clock(eta.arrival_low)}–{clock(eta.arrival_high)}), "
                        f"CT-ready {clock(eta.ct_ready_p50)}. Simulated GPS/traffic.",
                   dedup_key=f"eta:{tr.id}:{aud}:{int(eta.arrival_p50 // 5)}", sim_at=now.utc, transfer_id=tr.id,
                   payload={"shift_min": round(shift, 2)})
        log_event(db, day=now.day, sim_at=now.utc, kind="transfer.eta_update", category="transfer", exam_id=tr.exam_id,
                  message=f"{tr.code} ETA {word} {abs(shift):.1f} min → {clock(eta.arrival_p50)}; CT-ready {clock(eta.ct_ready_p50)}",
                  payload={"transfer_id": tr.id, "shift_min": round(shift, 2)})
        emit(db, {"type": "transfer.eta", "data": {"id": tr.id, "code": tr.code, **eta.as_dict()}})
    return eta.as_dict()


def arrive(db: Session, *, tr: TransferCase, now: SimNow, at_minute: float) -> None:
    _transition(tr, "arrived")
    tr.arrived_at = now.at(at_minute)
    tr.progress_km = tr.distance_km
    tr.position = list(tr.route[-1])
    tr.speed_kmh = 0.0
    db.add(AmbulanceEvent(transfer_id=tr.id, kind="arrived", at=tr.arrived_at, x=tr.position[0], y=tr.position[1],
                          progress_km=tr.distance_km, remaining_km=0.0))
    ex = tr.exam
    if ex is not None and ex.status == "scheduled":
        ex.status = "arrived"
        ex.arrived_at = tr.arrived_at
    update_eta(db, tr, now, notify_change=False)
    _sync_task(db, tr)
    rec = db.get(Hospital, tr.receiving_hospital_id)
    _record_fhir(db, F.encounter_resource(tr, tr.patient, db.get(Hospital, tr.referring_hospital_id), rec),
                 direction="outbound", frm=rec, to=None, transfer_id=tr.id)
    log_event(db, day=now.day, sim_at=tr.arrived_at, kind="transfer.arrived", category="transfer", exam_id=tr.exam_id,
              message=f"{tr.code} arrived at Hospital B — handover started, CT-ready predicted "
                      f"{clock(now.minutes(tr.predicted_ct_ready_at))}", payload={"transfer_id": tr.id})


def advance_ambulance(db: Session, tr: TransferCase, now: SimNow, t1: float) -> None:
    """Move a departed ambulance along its synthetic route up to sim minute t1 (simulated GPS feed)."""
    from app.simulation.synthetic import truth_elapsed_to_km, truth_km_at

    dep = now.minutes(tr.departed_at)
    total = truth_elapsed_to_km(tr.sim_profile, tr.distance_km, tr.distance_km)
    if dep + total <= t1:
        arrive(db, tr=tr, now=now, at_minute=dep + total)
        return
    km, v, held = truth_km_at(tr.sim_profile, tr.distance_km, t1 - dep)
    tr.progress_km = km
    tr.position = [round(c, 3) for c in point_at(tr.route, km)]
    tr.speed_kmh = round(v * 60, 1)
    counters = dict(tr.sim_profile.get("_runtime", {}))
    last_ping = counters.get("last_ping", dep)
    reported = set(counters.get("reported", []))
    changed = False
    for i, ev in enumerate(tr.sim_profile.get("events", [])):
        if held > 0 and abs(ev["at_km"] - km) < 1e-6 and i not in reported:
            reported.add(i)
            changed = True
            tr.traffic_delay_min = round(tr.traffic_delay_min + ev["delay_min"], 2)
            db.add(AmbulanceEvent(transfer_id=tr.id, kind="traffic_delay", at=now.at(t1), x=tr.position[0],
                                  y=tr.position[1], progress_km=km, remaining_km=tr.distance_km - km,
                                  delay_min=ev["delay_min"], note=ev.get("label")))
            log_event(db, day=now.day, sim_at=now.at(t1), kind="transfer.traffic", category="transfer",
                      exam_id=tr.exam_id, message=f"{tr.code}: {ev.get('label', 'traffic delay')} (+{ev['delay_min']:.1f} min reported)")
    if t1 - last_ping >= 2.0 or changed:
        db.add(AmbulanceEvent(transfer_id=tr.id, kind="gps", at=now.at(t1), x=tr.position[0], y=tr.position[1],
                              progress_km=round(km, 3), remaining_km=round(tr.distance_km - km, 3), speed_kmh=tr.speed_kmh))
        counters["last_ping"] = t1
        counters["reported"] = sorted(reported)
        prof = dict(tr.sim_profile)
        prof["_runtime"] = counters
        tr.sim_profile = prof
        db.flush()
        update_eta(db, tr, now)
        eta_min = now.minutes(tr.predicted_arrival_at)
        if eta_min is not None and eta_min - t1 <= INCOMING_NOTIFY_MIN:
            notify(db, kind="transfer.incoming", audience="staff", severity="info",
                   title=f"{tr.code} arriving in ~{max(0.0, eta_min - t1):.0f} min",
                   body=f"Prepare handover: CT-ready {clock(now.minutes(tr.predicted_ct_ready_at))}, "
                        f"{tr.exam.assigned_machine_id or 'machine TBC'}. Pre-registered via FHIR: {'yes' if tr.pre_registered else 'no'}.",
                   dedup_key=f"tr-incoming:{tr.id}", sim_at=now.at(t1), transfer_id=tr.id, window_min=240)


def planned_departure_due(tr: TransferCase, now: SimNow, t1: float) -> float | None:
    if tr.status not in ("accepted", "patient_ready") or tr.planned_departure_at is None:
        return None
    pd = now.minutes(tr.planned_departure_at)
    return pd if pd <= t1 else None


__all__ = ["create_transfer", "accept", "mark_ready", "depart", "arrive", "update_eta", "report_traffic",
           "advance_ambulance", "planned_departure_due", "timedelta"]
