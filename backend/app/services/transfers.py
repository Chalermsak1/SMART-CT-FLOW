"""Inter-hospital transfers between the simulated Hospital A (referring) and Hospital B (receiving).

GPS, traffic and hospital messaging are simulated. FHIR resources are exchanged
through an in-process mock network and validated structurally.

Referral P0 safety & accountability invariants:
- Acceptance may only be recorded by receiving-hospital staff and MUST name the deciding physician.
- Clinical priority is never assigned automatically from referral urgency/category (stays baseline 3 until
  authorised clinical staff explicitly set it).
- Manual arrival, manual ETA update and cancellation (with a reason and active-scan protection) are supported.
- Every milestone records both ``happened_at`` (when the event actually occurred) and ``recorded_at``
  (when it was entered into the system).
"""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.eta import internal_prep, point_at, predict_eta
from app.core import catalog as C
from app.core.errors import Conflict, Forbidden, NotFound, SafetyViolation, ValidationFailed
from app.core.timeutil import clock, ensure_utc, to_local_iso
from app.integrations.fhir import mapping as F
from app.integrations.fhir.validator import validate_resource
from app.models import (
    AmbulanceEvent, Hospital, IntegrationMessage, PredictionResult, QueueEntry, SchedulePlan, TransferCase, User,
)
from app.services import department as D
from app.services.audit import audit
from app.services.clock import SimNow
from app.services.events import emit, log_event
from app.services.intake import attach_truth, create_exam, create_patient, day_seq, next_code
from app.services.notifications import notify
from app.services.predictions import refresh_estimates
from app.simulation.synthetic import RECEIVING, make_profile, make_route, sample_truth

ETA_NOTIFY_SHIFT_MIN = 3.0
ETA_WARN_SHIFT_MIN = 10.0
ETA_MAX_MIN = 720.0
INCOMING_NOTIFY_MIN = 20.0
TRANSITIONS = {
    "requested": {"accepted", "cancelled"},
    "accepted": {"patient_ready", "departed", "arrived", "cancelled"},
    "patient_ready": {"departed", "arrived", "cancelled"},
    "departed": {"arrived", "cancelled"},
    "arrived": {"ct_ready", "cancelled"},
    "ct_ready": {"scanned", "cancelled"},
}


def resolve_event_times(
    now: SimNow, *, happened_at: datetime | None = None, happened_at_minute: float | None = None
) -> tuple[datetime, datetime]:
    """Return ``(happened_dt, recorded_dt)`` on the operational clock, ensuring happened_at is not in the future."""
    recorded_dt = now.utc
    if happened_at is not None and happened_at_minute is not None:
        raise ValidationFailed("provide either happened_at or happened_at_minute, not both")
    if happened_at_minute is not None:
        happened_dt = now.at(happened_at_minute)
    elif happened_at is not None:
        if happened_at.tzinfo is None:
            raise ValidationFailed("happened_at must include a timezone offset")
        happened_dt = ensure_utc(happened_at)
    else:
        happened_dt = recorded_dt
    if happened_dt > recorded_dt + timedelta(seconds=1):
        raise ValidationFailed("happened_at cannot be later than recorded_at (future event time)")
    return happened_dt, recorded_dt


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


def _require_receiving_staff(user: User | None, tr: TransferCase, action_label: str) -> None:
    if user is None:
        return
    if user.hospital is None or user.hospital.role != "receiving" or user.hospital.id != tr.receiving_hospital_id:
        raise Forbidden(f"Only receiving-hospital staff may {action_label}")


def _expire_open_transfer_plans(db: Session, tr: TransferCase) -> None:
    open_plans = db.scalars(
        select(SchedulePlan).where(SchedulePlan.kind == "transfer", SchedulePlan.status == "proposed")
    ).all()
    for p in open_plans:
        if tr.code in (p.reason or ""):
            p.status = "expired"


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
                    via: str = "api", happened_at: datetime | None = None,
                    happened_at_minute: float | None = None) -> TransferCase:
    if protocol not in C.PROTOCOLS:
        raise ValidationFailed(f"unknown protocol {protocol}")
    if mobility not in ("ambulatory", "wheelchair", "stretcher", "icu"):
        raise ValidationFailed(f"unknown mobility {mobility}")
    happened_dt, recorded_dt = resolve_event_times(now, happened_at=happened_at, happened_at_minute=happened_at_minute)
    ref = _hosp(db, code=referring_code)
    if ref.role != "referring":
        raise ValidationFailed(f"{referring_code} is not a referring hospital")
    rec = _hosp(db, role="receiving")
    patient = create_patient(db, hospital_id=ref.id, category="TRANSFER", mobility=mobility, isolation=isolation,
                             age_band=age_band, sex=sex, weight_kg=weight_kg, egfr=egfr, egfr_recent=egfr_recent,
                             iv_in_situ=iv_in_situ, clinical_note=clinical_summary, pseudo_id=pseudo_id)
    # Clinical priority is NEVER automatically escalated from referral urgency or category; only authorised
    # clinical staff (Perm.SET_PRIORITY) may set clinical priority with an audited reason.
    rule = D.readiness_rule(db, D.pathway_of_transfer(urgency)) if urgency in ("urgent", "semi_urgent") else {}
    exam = create_exam(db, patient=patient, protocol=protocol, contrast=contrast, priority=3, day=now.day,
                       status="requested", requested_at=happened_dt,
                       priority_set_by=None, priority_reason=None, await_egfr=rule.get("await_egfr", True))
    rng = np.random.default_rng(seed if seed is not None else 50_000 + day_seq(exam))
    attach_truth(db, exam, sample_truth(rng, protocol=protocol, contrast=exam.contrast, mobility=mobility,
                                        category="TRANSFER", isolation=isolation))
    route = make_route(rng, (ref.map_x, ref.map_y), (RECEIVING["x"], RECEIVING["y"]))
    dist = sum(float(np.hypot(b[0] - a[0], b[1] - a[1])) for a, b in zip(route, route[1:]))
    code = next_code(db, "tr", "TR")
    tr = TransferCase(code=code, patient_id=patient.id, exam_id=exam.id, referring_hospital_id=ref.id,
                      receiving_hospital_id=rec.id, status="requested", urgency=urgency,
                      clinical_summary=clinical_summary, requested_at=happened_dt, requested_recorded_at=recorded_dt,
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
    bundle = F.referral_bundle(patient=pat_res, service_request=sr, observations_=F.observations(patient, happened_dt),
                               task=F.task_resource(tr, patient, ref, rec))
    _record_fhir(db, bundle, direction="inbound", frm=ref, to=rec, transfer_id=tr.id)
    log_event(db, day=now.day, sim_at=happened_dt, recorded_at=recorded_dt, kind="transfer.requested",
              category="transfer", exam_id=exam.id,
              message=f"{code} referral from {ref.name.split(' (')[0]} — {C.PROTOCOLS[protocol]['name']}"
                      f"{' +C' if exam.contrast else ''}, {dist:.1f} km (via {via})",
              payload={"transfer_id": tr.id, "referring_hospital_id": tr.referring_hospital_id})
    notify(db, kind="transfer.requested", audience="transfer", severity="info",
           title=f"{code}: referral request from {ref.code}",
           body=f"{patient.pseudo_id} · {C.PROTOCOLS[protocol]['name']} · urgency {urgency.replace('_', ' ')}. Review and accept.",
           dedup_key=f"tr-req:{tr.id}", sim_at=recorded_dt, transfer_id=tr.id, patient_id=patient.id,
           payload={"referring_hospital_id": tr.referring_hospital_id})
    if user is not None:
        audit(db, user=user, action="transfer.create", entity_type="transfer", entity_id=tr.id,
              detail={"code": code, "referring": ref.code, "via": via,
                      "happened_at": to_local_iso(happened_dt), "recorded_at": to_local_iso(recorded_dt)})
    emit(db, {"type": "transfer.updated", "data": {"id": tr.id, "code": code, "status": tr.status,
                                                   "referring_hospital_id": tr.referring_hospital_id}})
    return tr


def accept(db: Session, *, tr: TransferCase, user: User | None, now: SimNow, accepting_physician: str,
           channel: str | None = "phone", note: str | None = None, happened_at: datetime | None = None,
           happened_at_minute: float | None = None):  # noqa: ANN201
    from app.services.schedule import propose  # local import (cycle)

    _require_receiving_staff(user, tr, "record referral acceptance")
    physician = (accepting_physician or "").strip()
    if len(physician) < 2:
        raise ValidationFailed("accepting_physician is required to accept a referral")
    happened_dt, recorded_dt = resolve_event_times(now, happened_at=happened_at, happened_at_minute=happened_at_minute)
    _transition(tr, "accepted")
    tr.accepted_at, tr.accepted_recorded_at = happened_dt, recorded_dt
    tr.accepted_by = user.id if user else None
    tr.accepting_physician = physician[:120]
    tr.acceptance_channel = (channel or "phone")[:24]
    if tr.exam is not None:
        tr.exam.status = "scheduled"
    update_eta(db, tr, now, notify_change=False)
    if tr.exam is not None:
        tr.exam.expected_arrival_at = tr.predicted_arrival_at
    _sync_task(db, tr)
    log_event(db, day=now.day, sim_at=happened_dt, recorded_at=recorded_dt, kind="transfer.accepted",
              category="transfer", exam_id=tr.exam_id,
              message=f"{tr.code} accepted by {tr.accepting_physician} (Hospital B) — CT-ready expected around "
                      f"{clock(now.minutes(tr.predicted_ct_ready_at))}",
              payload={"transfer_id": tr.id, "accepting_physician": tr.accepting_physician,
                       "channel": tr.acceptance_channel, "referring_hospital_id": tr.referring_hospital_id})
    plan = propose(db, user=user, now=now, kind="transfer",
                   reason=f"Reserve CT slot for {tr.code} around {clock(now.minutes(tr.predicted_ct_ready_at))}")
    notify(db, kind="transfer.incoming", audience="staff", severity="info",
           title=f"Incoming transfer {tr.code} — schedule v{plan.version} awaiting approval",
           body=f"Accepted by {tr.accepting_physician} · {tr.patient.pseudo_id} "
                f"{C.PROTOCOLS[tr.exam.protocol_code]['name']}; arrival "
                f"~{clock(now.minutes(tr.predicted_arrival_at))}, CT-ready ~{clock(now.minutes(tr.predicted_ct_ready_at))}.",
           dedup_key=f"tr-incoming-plan:{tr.id}", sim_at=recorded_dt, transfer_id=tr.id,
           payload={"plan_id": plan.id, "accepting_physician": tr.accepting_physician,
                    "referring_hospital_id": tr.referring_hospital_id})
    if user is not None:
        audit(db, user=user, action="transfer.accept", entity_type="transfer", entity_id=tr.id,
              detail={"plan_id": plan.id, "accepting_physician": tr.accepting_physician,
                      "channel": tr.acceptance_channel, "note": note,
                      "happened_at": to_local_iso(happened_dt), "recorded_at": to_local_iso(recorded_dt)})
    emit(db, {"type": "transfer.updated", "data": {"id": tr.id, "code": tr.code, "status": tr.status,
                                                   "referring_hospital_id": tr.referring_hospital_id}})
    return plan


def mark_ready(db: Session, *, tr: TransferCase, user: User | None, now: SimNow,
               happened_at: datetime | None = None, happened_at_minute: float | None = None,
               note: str | None = None) -> None:
    happened_dt, recorded_dt = resolve_event_times(now, happened_at=happened_at, happened_at_minute=happened_at_minute)
    _transition(tr, "patient_ready")
    tr.patient_ready_at, tr.patient_ready_recorded_at = happened_dt, recorded_dt
    _sync_task(db, tr)
    log_event(db, day=now.day, sim_at=happened_dt, recorded_at=recorded_dt, kind="transfer.patient_ready",
              category="transfer", exam_id=tr.exam_id,
              message=f"{tr.code}: patient ready for transport at referring hospital",
              payload={"transfer_id": tr.id, "note": note, "referring_hospital_id": tr.referring_hospital_id})
    emit(db, {"type": "transfer.updated", "data": {"id": tr.id, "code": tr.code, "status": tr.status,
                                                   "referring_hospital_id": tr.referring_hospital_id}})


def depart(db: Session, *, tr: TransferCase, user: User | None, now: SimNow, at_minute: float | None = None,
           happened_at: datetime | None = None, happened_at_minute: float | None = None,
           note: str | None = None) -> None:
    if at_minute is not None:
        happened_dt = recorded_dt = now.at(at_minute)
    else:
        happened_dt, recorded_dt = resolve_event_times(
            now, happened_at=happened_at, happened_at_minute=happened_at_minute
        )
    _transition(tr, "departed")
    tr.departed_at, tr.departed_recorded_at = happened_dt, recorded_dt
    tr.progress_km = 0.0
    tr.position = list(tr.route[0]) if tr.route else None
    db.add(AmbulanceEvent(transfer_id=tr.id, kind="departed", at=happened_dt, recorded_at=recorded_dt,
                          x=tr.position[0] if tr.position else None, y=tr.position[1] if tr.position else None,
                          progress_km=0.0, remaining_km=tr.distance_km, note=note))
    update_eta(db, tr, now, notify_change=False)
    if tr.exam is not None:
        tr.exam.expected_arrival_at = tr.predicted_arrival_at
    _sync_task(db, tr)
    log_event(db, day=now.day, sim_at=happened_dt, recorded_at=recorded_dt, kind="transfer.departed",
              category="transfer", exam_id=tr.exam_id,
              message=f"{tr.code} ambulance departed — expected arrival {clock(now.minutes(tr.predicted_arrival_at))} "
                      f"± {(now.minutes(tr.arrival_high_at) - now.minutes(tr.arrival_low_at)) / 2:.0f} min",
              payload={"transfer_id": tr.id, "referring_hospital_id": tr.referring_hospital_id})
    emit(db, {"type": "transfer.updated", "data": {"id": tr.id, "code": tr.code, "status": tr.status,
                                                   "referring_hospital_id": tr.referring_hospital_id}})


def set_manual_eta(db: Session, *, tr: TransferCase, eta_min: float, now: SimNow, user: User | None,
                   note: str | None = None, happened_at: datetime | None = None,
                   happened_at_minute: float | None = None):  # noqa: ANN201
    """Staff record a manual ETA update (e.g. phone/LINE update from the transport crew)."""
    if tr.status in ("arrived", "ct_ready", "scanned") or tr.arrived_at is not None:
        raise Conflict(f"{tr.code} has already arrived; arrival time is no longer an estimate")
    if tr.status == "cancelled":
        raise Conflict(f"{tr.code} has been cancelled")
    if not 0 < eta_min <= ETA_MAX_MIN:
        raise ValidationFailed(f"expected arrival must be within {ETA_MAX_MIN:.0f} minutes")
    happened_dt, recorded_dt = resolve_event_times(now, happened_at=happened_at, happened_at_minute=happened_at_minute)
    old_eta = now.minutes(tr.predicted_arrival_at)
    target_min = now.minute + eta_min
    tr.manual_eta_at = now.at(target_min)
    tr.manual_eta_note = note.strip()[:200] if note and note.strip() else None
    if tr.status in ("requested", "accepted", "patient_ready") and tr.planned_departure_at is not None:
        if now.minutes(tr.planned_departure_at) > target_min:
            tr.planned_departure_at = now.at(max(now.minute, target_min - 5.0))
    eta = update_eta(db, tr, now, notify_change=False)
    if tr.exam is not None:
        tr.exam.expected_arrival_at = tr.predicted_arrival_at
    new_eta = eta["arrival_p50"]
    shift = (new_eta - old_eta) if old_eta is not None else 0.0
    clean_note = tr.manual_eta_note
    db.add(AmbulanceEvent(
        transfer_id=tr.id, kind="eta_update", at=happened_dt, recorded_at=recorded_dt,
        x=tr.position[0] if tr.position else None, y=tr.position[1] if tr.position else None,
        progress_km=tr.progress_km, remaining_km=eta["remaining_km"],
        eta_at=tr.predicted_arrival_at, eta_low_at=tr.arrival_low_at, eta_high_at=tr.arrival_high_at,
        delay_min=round(shift, 2), note=clean_note or "Manual ETA update",
    ))
    word = "delayed" if shift >= 0 else "earlier"
    sev = "warning" if shift >= ETA_WARN_SHIFT_MIN else "info"
    for aud in ("transfer", "staff"):
        notify(
            db, kind="transfer.eta_changed", audience=aud, severity=sev,
            title=f"{tr.code} expected arrival updated to {clock(new_eta)} ({shift:+.0f} min)",
            body=f"Expected arrival {clock(new_eta)} ({clock(eta['arrival_low'])}–{clock(eta['arrival_high'])}), "
                 f"CT-ready around {clock(eta['ct_ready_p50'])}." + (f" Note: {clean_note}." if clean_note else ""),
            dedup_key=f"eta:{tr.id}:{aud}", sim_at=recorded_dt, transfer_id=tr.id, window_min=240,
            payload={"shift_min": round(shift, 2), "subject_key": f"eta:{tr.id}",
                     "referring_hospital_id": tr.referring_hospital_id},
        )
    log_event(
        db, day=now.day, sim_at=happened_dt, recorded_at=recorded_dt, kind="transfer.eta_update", category="transfer",
        exam_id=tr.exam_id,
        message=f"{tr.code} manual ETA update → {clock(new_eta)} ({shift:+.0f} min); CT-ready ~{clock(eta['ct_ready_p50'])}"
                + (f" — {clean_note}" if clean_note else ""),
        payload={"transfer_id": tr.id, "shift_min": round(shift, 2), "word": word,
                 "referring_hospital_id": tr.referring_hospital_id},
    )
    _sync_task(db, tr)
    plan = None
    if tr.status in ("accepted", "patient_ready", "departed"):
        open_tr_plans = [
            p for p in db.scalars(
                select(SchedulePlan).where(SchedulePlan.kind == "transfer", SchedulePlan.status == "proposed")
            ).all()
            if tr.code in (p.reason or "")
        ]
        if open_tr_plans:
            from app.services.schedule import propose

            for p in open_tr_plans:
                p.status = "expired"
            plan = propose(
                db, user=user, now=now, kind="transfer",
                reason=f"Reserve CT slot for {tr.code} around {clock(now.minutes(tr.predicted_ct_ready_at))}",
            )
    emit(db, {"type": "transfer.eta", "data": {"id": tr.id, "code": tr.code,
                                               "referring_hospital_id": tr.referring_hospital_id, **eta}})
    emit(db, {"type": "transfer.updated", "data": {"id": tr.id, "code": tr.code, "status": tr.status,
                                                   "referring_hospital_id": tr.referring_hospital_id}})
    return plan


def manual_arrive(db: Session, *, tr: TransferCase, user: User | None, now: SimNow, note: str | None = None,
                  happened_at: datetime | None = None, happened_at_minute: float | None = None) -> None:
    """Receiving-hospital staff manually record that the transferred patient has arrived at the door."""
    _require_receiving_staff(user, tr, "record patient arrival at the receiving hospital")
    if tr.status == "arrived" or tr.arrived_at is not None:
        raise Conflict(f"{tr.code} has already arrived ({clock(now.minutes(tr.arrived_at))})")
    if tr.status == "requested":
        raise Conflict(f"{tr.code} has not been accepted yet")
    if tr.status == "cancelled":
        raise Conflict(f"{tr.code} has been cancelled")
    happened_dt, recorded_dt = resolve_event_times(now, happened_at=happened_at, happened_at_minute=happened_at_minute)
    if tr.departed_at is not None and happened_dt < ensure_utc(tr.departed_at) - timedelta(seconds=1):
        raise ValidationFailed("arrival time cannot be earlier than departure time")
    prev_eta = now.minutes(tr.predicted_arrival_at)
    arr_min = now.minutes(happened_dt)
    eta_err = round(arr_min - prev_eta, 2) if prev_eta is not None else None
    if tr.departed_at is None:
        tr.departed_at = happened_dt
        tr.departed_recorded_at = tr.departed_recorded_at or recorded_dt
    arrive(
        db, tr=tr, now=now, at_minute=arr_min, recorded_at=recorded_dt,
        note=note.strip()[:200] if note and note.strip() else "Manual arrival recorded by receiving staff",
        eta_error_min=eta_err,
    )
    emit(db, {"type": "transfer.updated", "data": {"id": tr.id, "code": tr.code, "status": tr.status,
                                                   "referring_hospital_id": tr.referring_hospital_id}})


def cancel(db: Session, *, tr: TransferCase, reason: str, now: SimNow, user: User | None,
           happened_at: datetime | None = None, happened_at_minute: float | None = None) -> None:
    """Cancel / stand down an inter-hospital transfer with a reason (never once the patient is in the CT room)."""
    if tr.status == "cancelled":
        raise Conflict(f"{tr.code} is already cancelled")
    if tr.status == "scanned" or (tr.exam is not None and tr.exam.started):
        raise SafetyViolation(f"{tr.code} cannot be cancelled once the patient is in the CT room or scanned")
    clean_reason = (reason or "").strip()[:200]
    if len(clean_reason) < 3:
        raise ValidationFailed("a cancellation requires a reason of at least 3 characters")
    happened_dt, recorded_dt = resolve_event_times(now, happened_at=happened_at, happened_at_minute=happened_at_minute)
    _transition(tr, "cancelled")
    tr.cancelled_at, tr.cancelled_recorded_at = happened_dt, recorded_dt
    tr.cancelled_by = user.id if user else None
    tr.cancel_reason = clean_reason
    tr.buffer_reserved = False
    if tr.exam is not None:
        tr.exam.status = "cancelled"
        tr.exam.cancelled_at = happened_dt
        q = db.scalars(select(QueueEntry).where(QueueEntry.exam_id == tr.exam.id)).first()
        if q is not None and q.status == "waiting":
            q.status = "removed"
    _expire_open_transfer_plans(db, tr)
    _sync_task(db, tr)
    for aud in ("transfer", "staff"):
        notify(
            db, kind="transfer.cancelled", audience=aud, severity="info",
            title=f"{tr.code} transfer cancelled",
            body=f"{clean_reason}. Reserved CT slot released.",
            dedup_key=f"tr-cancel:{tr.id}:{aud}", sim_at=recorded_dt, transfer_id=tr.id,
            payload={"reason": clean_reason, "subject_key": f"cancel:{tr.id}",
                     "referring_hospital_id": tr.referring_hospital_id},
        )
    log_event(
        db, day=now.day, sim_at=happened_dt, recorded_at=recorded_dt, kind="transfer.cancelled",
        category="transfer", exam_id=tr.exam_id,
        message=f"{tr.code} cancelled: {clean_reason}",
        payload={"transfer_id": tr.id, "reason": clean_reason, "referring_hospital_id": tr.referring_hospital_id},
    )
    emit(db, {"type": "transfer.updated", "data": {"id": tr.id, "code": tr.code, "status": tr.status,
                                                   "referring_hospital_id": tr.referring_hospital_id}})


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
    if tr.manual_eta_at is not None:
        tr.manual_eta_at = tr.manual_eta_at + timedelta(minutes=delay_min)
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
    manual_arr = now.minutes(tr.manual_eta_at) if (tr.arrived_at is None and tr.manual_eta_at is not None) else None
    return predict_eta(now=now.minute, distance_km=tr.distance_km, progress_km=tr.progress_km,
                       departed_at=now.minutes(tr.departed_at), planned_departure=now.minutes(tr.planned_departure_at),
                       arrived_at=now.minutes(tr.arrived_at), observed_speed_km_per_min=observed_speed(db, tr, now),
                       reported_delay_remaining_min=reported_delay_remaining(tr, now), prep=prep,
                       manual_arrival_at=manual_arr)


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
        db.add(AmbulanceEvent(transfer_id=tr.id, kind="eta_update", at=now.utc, recorded_at=now.utc,
                              x=tr.position[0] if tr.position else None,
                              y=tr.position[1] if tr.position else None, progress_km=tr.progress_km,
                              remaining_km=eta.remaining_km, eta_at=tr.predicted_arrival_at, eta_low_at=tr.arrival_low_at,
                              eta_high_at=tr.arrival_high_at, delay_min=round(shift, 2)))
        db.add(PredictionResult(kind="eta", transfer_id=tr.id, model_label="eta-blend-1.0", sim_at=now.utc,
                                inputs={"remaining_km": eta.remaining_km, "speed": eta.speed_used_km_per_min},
                                p50=eta.arrival_p50, p80=eta.arrival_p50 + 0.8 * (eta.arrival_high - eta.arrival_p50),
                                p90=eta.arrival_high, uncertainty=eta.arrival_high - eta.arrival_low))
        word = "delayed" if shift > 0 else "earlier"
        sev = "warning" if shift >= ETA_WARN_SHIFT_MIN else "info"
        for aud in ("transfer", "staff"):
            notify(db, kind="transfer.eta_changed", audience=aud, severity=sev,
                   title=f"{tr.code} arrival {word} by {abs(shift):.0f} min",
                   body=f"Expected arrival {clock(eta.arrival_p50)} ({clock(eta.arrival_low)}–{clock(eta.arrival_high)}), "
                        f"CT-ready around {clock(eta.ct_ready_p50)}.",
                   dedup_key=f"eta:{tr.id}:{aud}", sim_at=now.utc, transfer_id=tr.id, window_min=240,
                   payload={"shift_min": round(shift, 2), "subject_key": f"eta:{tr.id}",
                            "referring_hospital_id": tr.referring_hospital_id})
        log_event(db, day=now.day, sim_at=now.utc, recorded_at=now.utc, kind="transfer.eta_update", category="transfer",
                  exam_id=tr.exam_id,
                  message=f"{tr.code} arrival {word} {abs(shift):.1f} min → {clock(eta.arrival_p50)}; CT-ready ~{clock(eta.ct_ready_p50)}",
                  payload={"transfer_id": tr.id, "shift_min": round(shift, 2),
                           "referring_hospital_id": tr.referring_hospital_id})
        emit(db, {"type": "transfer.eta", "data": {"id": tr.id, "code": tr.code,
                                                   "referring_hospital_id": tr.referring_hospital_id, **eta.as_dict()}})
    return eta.as_dict()


def arrive(db: Session, *, tr: TransferCase, now: SimNow, at_minute: float,
           recorded_at: datetime | None = None, note: str | None = None,
           eta_error_min: float | None = None) -> None:
    _transition(tr, "arrived")
    happened_dt = now.at(at_minute)
    rec_dt = recorded_at or happened_dt
    tr.arrived_at, tr.arrived_recorded_at = happened_dt, rec_dt
    tr.progress_km = tr.distance_km
    tr.position = list(tr.route[-1]) if tr.route else tr.position
    tr.speed_kmh = 0.0
    db.add(AmbulanceEvent(transfer_id=tr.id, kind="arrived", at=happened_dt, recorded_at=rec_dt,
                          x=tr.position[0] if tr.position else None, y=tr.position[1] if tr.position else None,
                          progress_km=tr.distance_km, remaining_km=0.0, delay_min=eta_error_min, note=note))
    ex = tr.exam
    if ex is not None and ex.status in ("requested", "scheduled"):
        ex.status = "arrived"
        ex.arrived_at = tr.arrived_at
    update_eta(db, tr, now, notify_change=False)
    _sync_task(db, tr)
    rec = db.get(Hospital, tr.receiving_hospital_id)
    _record_fhir(db, F.encounter_resource(tr, tr.patient, db.get(Hospital, tr.referring_hospital_id), rec),
                 direction="outbound", frm=rec, to=None, transfer_id=tr.id)
    err_txt = (
        f" ({abs(eta_error_min):.0f} min {'later' if eta_error_min >= 0 else 'earlier'} than expected)"
        if eta_error_min is not None else ""
    )
    log_event(db, day=now.day, sim_at=happened_dt, recorded_at=rec_dt, kind="transfer.arrived", category="transfer",
              exam_id=tr.exam_id,
              message=f"{tr.code} arrived at Hospital B{err_txt} — handover started, CT-ready expected around "
                      f"{clock(now.minutes(tr.predicted_ct_ready_at))}",
              payload={"transfer_id": tr.id, "eta_error_min": eta_error_min,
                       "referring_hospital_id": tr.referring_hospital_id})


def advance_ambulance(db: Session, tr: TransferCase, now: SimNow, t1: float) -> None:
    """Move a departed ambulance along its synthetic route up to sim minute t1 (simulated GPS feed)."""
    from app.simulation.synthetic import truth_elapsed_to_km, truth_km_at

    dep = now.minutes(tr.departed_at)
    total = truth_elapsed_to_km(tr.sim_profile, tr.distance_km, tr.distance_km)
    manual_arr = now.minutes(tr.manual_eta_at) if tr.manual_eta_at is not None else None
    effective_arr = max(dep + total, manual_arr) if manual_arr is not None else (dep + total)
    if effective_arr <= t1:
        prev_eta = now.minutes(tr.predicted_arrival_at)
        eta_err = round(effective_arr - prev_eta, 2) if prev_eta is not None else None
        arrive(db, tr=tr, now=now, at_minute=effective_arr, recorded_at=now.at(effective_arr), eta_error_min=eta_err)
        return
    km, v, held = truth_km_at(tr.sim_profile, tr.distance_km, t1 - dep)
    if manual_arr is not None and km >= tr.distance_km:
        km = round(tr.distance_km * 0.96, 3)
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
            db.add(AmbulanceEvent(transfer_id=tr.id, kind="traffic_delay", at=now.at(t1), recorded_at=now.at(t1),
                                  x=tr.position[0], y=tr.position[1], progress_km=km,
                                  remaining_km=tr.distance_km - km, delay_min=ev["delay_min"], note=ev.get("label")))
            log_event(db, day=now.day, sim_at=now.at(t1), recorded_at=now.at(t1), kind="transfer.traffic",
                      category="transfer", exam_id=tr.exam_id,
                      message=f"{tr.code}: {ev.get('label', 'traffic delay')} (+{ev['delay_min']:.1f} min reported)",
                      payload={"transfer_id": tr.id, "referring_hospital_id": tr.referring_hospital_id})
    if t1 - last_ping >= 2.0 or changed:
        db.add(AmbulanceEvent(transfer_id=tr.id, kind="gps", at=now.at(t1), recorded_at=now.at(t1), x=tr.position[0],
                              y=tr.position[1], progress_km=round(km, 3), remaining_km=round(tr.distance_km - km, 3),
                              speed_kmh=tr.speed_kmh))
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
                   title=f"{tr.code} arriving soon (~{clock(eta_min)})",
                   body=f"Prepare handover: CT-ready around {clock(now.minutes(tr.predicted_ct_ready_at))}, "
                        f"{tr.exam.assigned_machine_id or 'room TBC'}. Pre-registered: {'yes' if tr.pre_registered else 'no'}.",
                   dedup_key=f"tr-incoming:{tr.id}", sim_at=now.at(t1), transfer_id=tr.id, window_min=240,
                   payload={"referring_hospital_id": tr.referring_hospital_id})


def planned_departure_due(tr: TransferCase, now: SimNow, t1: float) -> float | None:
    if tr.status not in ("accepted", "patient_ready") or tr.planned_departure_at is None:
        return None
    pd = now.minutes(tr.planned_departure_at)
    return pd if pd <= t1 else None


__all__ = [
    "create_transfer", "accept", "mark_ready", "depart", "arrive", "manual_arrive", "set_manual_eta", "cancel",
    "update_eta", "report_traffic", "advance_ambulance", "planned_departure_due", "resolve_event_times", "timedelta",
]
