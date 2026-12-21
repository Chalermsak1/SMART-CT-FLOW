"""Inter-hospital transfers (Hospital A -> Hospital B), simulated ambulance tracking and ETA."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import (
    IdempotencyKey, PageParams, can_read_clinical, get_current_user, not_in_clinical_build, ops_write, page,
    referring_hospital_id, require, require_receiving_hospital_staff,
)
from app.core.errors import Forbidden, NotFound
from app.core.permissions import Perm, has_perm
from app.core.timeutil import to_local_iso
from app.database.session import get_db
from app.integrations.fhir import mapping as F
from app.models import AmbulanceEvent, Hospital, IntegrationMessage, TransferCase, User
from app.schemas.requests import (
    MessageSent, ReplySave, ReplyText, TrafficReport, TransferAccept, TransferArrive, TransferCancel, TransferCreate,
    TransferEtaUpdate, TransferEventTime,
)
from app.services import idempotency as I
from app.services import handshake as H
from app.services import transfers as T
from app.services.audit import audit
from app.services.clock import sim_now
from app.services.queue import transfer_dict
from app.services.schedule import plan_summary

router = APIRouter(prefix="/transfers", tags=["transfers"])


def _get(db: Session, tid: int, user: User | None = None) -> TransferCase:
    tr = db.get(TransferCase, tid)
    if tr is None:
        raise NotFound("transfer not found")
    if user is not None:
        ref_hosp_id = referring_hospital_id(user)
        if ref_hosp_id is not None and tr.referring_hospital_id != ref_hosp_id:
            raise Forbidden("You may only access referrals from your own hospital")
    return tr


def _out(db: Session, tr: TransferCase, user: User) -> dict:
    hospitals = {h.id: h for h in db.scalars(select(Hospital)).all()}
    d = transfer_dict(tr, sim_now(db), hospitals)
    if not can_read_clinical(user):
        d["clinical_summary"] = None
    return d


def _require_any_perm(user: User, *perms: Perm, db: Session) -> None:
    if not any(has_perm(user.role, p) for p in perms):
        needed = " or ".join(p.value for p in perms)
        audit(db, user=user, action=f"perm.denied:{needed}", outcome="denied")
        db.commit()
        raise Forbidden(f"Role '{user.role}' lacks required permission ({needed})")


@router.post("", status_code=201, summary="Hospital A creates a referral (FHIR Bundle exchanged over the mock network)")
def create(body: TransferCreate, idem: str | None = IdempotencyKey, db: Session = Depends(get_db),
           user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None:
        target_hosp = db.scalars(select(Hospital).where(Hospital.code == body.referring_code)).first()
        if target_hosp is not None and target_hosp.role == "referring" and target_hosp.id != ref_hosp_id:
            raise Forbidden("You may only create referrals for your own hospital")
    with ops_write():
        json_payload = body.model_dump(mode="json")
        cached = I.lookup(db, key=idem, user_id=user.id, scope="transfer.create", payload=json_payload)
        if cached:
            return cached["body"] | {"idempotent_replay": True}
        tr = T.create_transfer(db, user=user, now=sim_now(db), **body.model_dump())
        db.flush()
        out = _out(db, tr, user)
        I.store(db, key=idem, user_id=user.id, scope="transfer.create", payload=json_payload, status_code=201, body=out)
        db.commit()
        return out


@router.get("")
def list_transfers(params: PageParams = Depends(), status: str | None = None, db: Session = Depends(get_db),
                   user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    stmt = select(TransferCase)
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None:
        stmt = stmt.where(TransferCase.referring_hospital_id == ref_hosp_id)
    if status:
        stmt = stmt.where(TransferCase.status.in_(status.split(",")))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(TransferCase.requested_at).limit(params.limit).offset(params.offset)).all()
    return page([_out(db, t, user) for t in rows], total, params)


@router.get("/hospitals", summary="Synthetic hospital directory (referring A/C, receiving B) — no patient data")
def hospitals(db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> list[dict]:
    rows = db.scalars(select(Hospital).order_by(Hospital.role.desc(), Hospital.code)).all()
    return [{"code": h.code, "name": h.name, "role": h.role} for h in rows]


@router.get("/{tid}")
def get_transfer(tid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    return _out(db, _get(db, tid, user), user)


@router.get("/{tid}/eta", summary="Current arrival ETA (P50 + window) and CT-ready = arrival + internal prep")
def eta(tid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    tr = _get(db, tid, user)
    p = T.eta_for(db, tr, sim_now(db))
    return {"transfer_id": tr.id, "code": tr.code, "status": tr.status, **p.as_dict(),
            "disclaimer": "Simulated GPS and traffic on a synthetic map — not a real tracking feed."}


@router.get("/{tid}/track", summary="Simulated ambulance telemetry (GPS pings, traffic, ETA updates)")
def track(tid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    tr = _get(db, tid, user)
    now = sim_now(db)
    rows = db.scalars(select(AmbulanceEvent).where(AmbulanceEvent.transfer_id == tr.id).order_by(AmbulanceEvent.at)).all()
    return {"transfer_id": tr.id, "route": tr.route, "events": [
        {"kind": e.kind, "at": now.minutes(e.at), "happened_at": to_local_iso(e.at),
         "recorded": now.minutes(e.recorded_at or e.at), "recorded_at": to_local_iso(e.recorded_at or e.at),
         "x": e.x, "y": e.y, "progress_km": e.progress_km, "remaining_km": e.remaining_km,
         "speed_kmh": e.speed_kmh, "eta": now.minutes(e.eta_at), "delay_min": e.delay_min,
         "note": e.note} for e in rows]}


@router.post("/{tid}/accept", summary="Receiving hospital staff record acceptance with a named deciding physician")
def accept(tid: int, body: TransferAccept, db: Session = Depends(get_db),
           user: User = Depends(get_current_user)) -> dict:
    _require_any_perm(user, Perm.MANAGE_TRANSFERS, Perm.SET_PRIORITY, db=db)
    with ops_write():
        tr = _get(db, tid, user)
        require_receiving_hospital_staff(user, tr.receiving_hospital_id)
        plan = T.accept(
            db, tr=tr, user=user, now=sim_now(db), accepting_physician=body.accepting_physician,
            channel=body.channel, note=body.note, happened_at=body.happened_at,
            happened_at_minute=body.happened_at_minute,
        )
        db.commit()
        out = _out(db, tr, user)
        if plan is not None:
            out["proposed_plan"] = plan_summary(plan)
        return out


@router.post("/{tid}/patient-ready")
def patient_ready(tid: int, body: TransferEventTime | None = Body(default=None), db: Session = Depends(get_db),
                  user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    with ops_write():
        tr = _get(db, tid, user)
        now = sim_now(db)
        T.mark_ready(
            db, tr=tr, user=user, now=now,
            happened_at=body.happened_at if body else None,
            happened_at_minute=body.happened_at_minute if body else None,
            note=body.note if body else None,
        )
        audit(db, user=user, action="transfer.mark_ready", entity_type="transfer", entity_id=tr.id,
              detail={"happened_at": to_local_iso(tr.patient_ready_at),
                      "recorded_at": to_local_iso(tr.patient_ready_recorded_at)})
        db.commit()
        return _out(db, tr, user)


@router.post("/{tid}/depart")
def depart(tid: int, body: TransferEventTime | None = Body(default=None), db: Session = Depends(get_db),
           user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    with ops_write():
        tr = _get(db, tid, user)
        now = sim_now(db)
        T.depart(
            db, tr=tr, user=user, now=now,
            happened_at=body.happened_at if body else None,
            happened_at_minute=body.happened_at_minute if body else None,
            note=body.note if body else None,
        )
        audit(db, user=user, action="transfer.depart", entity_type="transfer", entity_id=tr.id,
              detail={"happened_at": to_local_iso(tr.departed_at),
                      "recorded_at": to_local_iso(tr.departed_recorded_at)})
        db.commit()
        return _out(db, tr, user)


@router.post("/{tid}/eta", summary="Manually update expected arrival time (ETA) for an active transfer")
def update_eta_ep(tid: int, body: TransferEtaUpdate, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)) -> dict:
    _require_any_perm(user, Perm.MANAGE_TRANSFERS, Perm.CREATE_EMERGENCY, db=db)
    with ops_write():
        tr = _get(db, tid, user)
        now = sim_now(db)
        happened_dt, recorded_dt = T.resolve_event_times(
            now, happened_at=body.happened_at, happened_at_minute=body.happened_at_minute
        )
        plan = T.set_manual_eta(
            db, tr=tr, eta_min=body.eta_min, now=now, user=user, note=body.note,
            happened_at=body.happened_at, happened_at_minute=body.happened_at_minute,
        )
        audit(db, user=user, action="transfer.eta", entity_type="transfer", entity_id=tr.id,
              detail={"eta_min": body.eta_min, "new_arrival": to_local_iso(tr.predicted_arrival_at),
                      "note": body.note, "happened_at": to_local_iso(happened_dt),
                      "recorded_at": to_local_iso(recorded_dt)})
        db.commit()
        out = _out(db, tr, user)
        if plan is not None:
            out["proposed_plan"] = plan_summary(plan)
        return out


@router.post("/{tid}/arrived", summary="Receiving hospital manually records patient arrival at the door")
def arrived(tid: int, body: TransferArrive | None = Body(default=None), db: Session = Depends(get_db),
            user: User = Depends(get_current_user)) -> dict:
    _require_any_perm(user, Perm.MANAGE_TRANSFERS, Perm.CREATE_EMERGENCY, Perm.OPERATE_QUEUE, db=db)
    with ops_write():
        tr = _get(db, tid, user)
        require_receiving_hospital_staff(user, tr.receiving_hospital_id)
        now = sim_now(db)
        T.manual_arrive(
            db, tr=tr, user=user, now=now,
            note=body.note if body else None,
            happened_at=body.happened_at if body else None,
            happened_at_minute=body.happened_at_minute if body else None,
        )
        audit(db, user=user, action="transfer.arrived", entity_type="transfer", entity_id=tr.id,
              detail={"note": body.note if body else None,
                      "happened_at": to_local_iso(tr.arrived_at),
                      "recorded_at": to_local_iso(tr.arrived_recorded_at)})
        db.commit()
        return _out(db, tr, user)


@router.post("/{tid}/cancel", summary="Cancel / stand down a transfer with a reason (releases any reserved CT slot)")
def cancel(tid: int, body: TransferCancel, db: Session = Depends(get_db),
           user: User = Depends(get_current_user)) -> dict:
    _require_any_perm(user, Perm.MANAGE_TRANSFERS, Perm.CREATE_EMERGENCY, Perm.MANAGE_EXAMS, db=db)
    with ops_write():
        tr = _get(db, tid, user)
        now = sim_now(db)
        T.cancel(
            db, tr=tr, reason=body.reason, now=now, user=user,
            happened_at=body.happened_at, happened_at_minute=body.happened_at_minute,
        )
        audit(db, user=user, action="transfer.cancel", entity_type="transfer", entity_id=tr.id,
              detail={"reason": tr.cancel_reason,
                      "happened_at": to_local_iso(tr.cancelled_at),
                      "recorded_at": to_local_iso(tr.cancelled_recorded_at)})
        db.commit()
        return _out(db, tr, user)


@router.post("/{tid}/traffic", dependencies=[Depends(not_in_clinical_build)], summary="Report a traffic hold for a simulated ambulance (demo / 'delayed transfer')")
def traffic(tid: int, body: TrafficReport, db: Session = Depends(get_db),
            user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    with ops_write():
        tr = _get(db, tid, user)
        T.report_traffic(db, tr=tr, delay_min=body.delay_min, now=sim_now(db), user=user)
        db.commit()
        return _out(db, tr, user)


@router.get("/{tid}/fhir", summary="FHIR R4-shaped resources for this transfer (mock integration)")
def fhir(tid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_CLINICAL))) -> dict:
    tr = _get(db, tid, user)
    ref, rec = db.get(Hospital, tr.referring_hospital_id), db.get(Hospital, tr.receiving_hospital_id)
    msgs = db.scalars(select(IntegrationMessage).where(IntegrationMessage.transfer_id == tr.id)
                      .order_by(IntegrationMessage.id)).all()
    return {
        "resources": [F.patient_resource(tr.patient, ref),
                      F.service_request(tr.exam, tr.patient, ref, rec, tr.fhir_service_request_id or F.fhir_id("sr", tr.code),
                                        tr.clinical_summary),
                      F.task_resource(tr, tr.patient, ref, rec), F.encounter_resource(tr, tr.patient, ref, rec),
                      *F.observations(tr.patient, tr.requested_at)],
        "messages": [{"id": m.id, "direction": m.direction, "resource_type": m.resource_type, "logical_id": m.logical_id,
                      "valid": m.valid, "errors": m.errors} for m in msgs],
        "disclaimer": "FHIR R4-compatible structure exchanged over an in-process mock network; not validated "
                      "against a production HIS or certified FHIR server.",
    }


# ---------------------------------------------------------------------- the message out, the reply in
@router.get("/{tid}/message", summary="The message with what CT needs, for staff to copy into their own channel")
def referral_message(tid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    tr = _get(db, tid, user)
    require_receiving_hospital_staff(user, tr.receiving_hospital_id)
    return {"code": tr.code, "message": H.outbound_message(db, tr), "template": H.REPLY_TEMPLATE.format(code=tr.code)}


@router.post("/{tid}/message/sent", summary="Record that a person sent the message (and by which channel)")
def message_sent(tid: int, body: MessageSent, db: Session = Depends(get_db),
                 user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    with ops_write():
        tr = _get(db, tid, user)
        require_receiving_hospital_staff(user, tr.receiving_hospital_id)
        now = sim_now(db)
        happened, _ = T.resolve_event_times(now, happened_at=body.happened_at, happened_at_minute=body.happened_at_minute)
        H.mark_sent(db, tr=tr, channel=body.channel, happened_at=happened, user=user, now=now)
        db.commit()
        return {"code": tr.code, "channel": body.channel, "sent_at": to_local_iso(happened)}


@router.post("/{tid}/reply/preview", summary="Read a pasted reply by fixed rules; nothing is saved")
def reply_preview(tid: int, body: ReplyText, db: Session = Depends(get_db),
                  user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    tr = _get(db, tid, user)
    require_receiving_hospital_staff(user, tr.receiving_hospital_id)
    parsed = H.preview_reply(tr, body.text)
    return {"code": parsed.code, "departed": parsed.departed, "fields": parsed.fields,
            "already_checked": H.already_checked(db, tr)}


@router.post("/{tid}/reply", summary="Save only the confirmed items of a pasted reply, as reported by LINE")
def reply_save(tid: int, body: ReplySave, db: Session = Depends(get_db),
               user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    with ops_write():
        tr = _get(db, tid, user)
        require_receiving_hospital_staff(user, tr.receiving_hospital_id)
        out = H.save_reply(db, tr=tr, text=body.text, confirm=list(body.confirm),
                           departed_confirmed=body.departed_confirmed, user=user, now=sim_now(db))
        db.commit()
        return out
