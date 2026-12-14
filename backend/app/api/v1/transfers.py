"""Inter-hospital transfers (Hospital A -> Hospital B), simulated ambulance tracking and ETA."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import IdempotencyKey, PageParams, can_read_clinical, ops_write, page, require
from app.core.errors import NotFound
from app.core.permissions import Perm
from app.database.session import get_db
from app.integrations.fhir import mapping as F
from app.models import AmbulanceEvent, Hospital, IntegrationMessage, TransferCase, User
from app.schemas.requests import TrafficReport, TransferCreate
from app.services import idempotency as I
from app.services import transfers as T
from app.services.audit import audit
from app.services.clock import sim_now
from app.services.queue import transfer_dict
from app.services.schedule import plan_summary

router = APIRouter(prefix="/transfers", tags=["transfers"])


def _get(db: Session, tid: int) -> TransferCase:
    tr = db.get(TransferCase, tid)
    if tr is None:
        raise NotFound("transfer not found")
    return tr


def _out(db: Session, tr: TransferCase, user: User) -> dict:
    hospitals = {h.id: h for h in db.scalars(select(Hospital)).all()}
    d = transfer_dict(tr, sim_now(db), hospitals)
    if not can_read_clinical(user):
        d["clinical_summary"] = None
    return d


@router.post("", status_code=201, summary="Hospital A creates a referral (FHIR Bundle exchanged over the mock network)")
def create(body: TransferCreate, idem: str | None = IdempotencyKey, db: Session = Depends(get_db),
           user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    with ops_write():
        payload = body.model_dump()
        cached = I.lookup(db, key=idem, user_id=user.id, scope="transfer.create", payload=payload)
        if cached:
            return cached["body"] | {"idempotent_replay": True}
        tr = T.create_transfer(db, user=user, now=sim_now(db), **payload)
        db.flush()
        out = _out(db, tr, user)
        I.store(db, key=idem, user_id=user.id, scope="transfer.create", payload=payload, status_code=201, body=out)
        db.commit()
        return out


@router.get("")
def list_transfers(params: PageParams = Depends(), status: str | None = None, db: Session = Depends(get_db),
                   user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    stmt = select(TransferCase)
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
    return _out(db, _get(db, tid), user)


@router.get("/{tid}/eta", summary="Current arrival ETA (P50 + window) and CT-ready = arrival + internal prep")
def eta(tid: int, db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    tr = _get(db, tid)
    p = T.eta_for(db, tr, sim_now(db))
    return {"transfer_id": tr.id, "code": tr.code, "status": tr.status, **p.as_dict(),
            "disclaimer": "Simulated GPS and traffic on a synthetic map — not a real tracking feed."}


@router.get("/{tid}/track", summary="Simulated ambulance telemetry (GPS pings, traffic, ETA updates)")
def track(tid: int, db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    tr = _get(db, tid)
    now = sim_now(db)
    rows = db.scalars(select(AmbulanceEvent).where(AmbulanceEvent.transfer_id == tr.id).order_by(AmbulanceEvent.at)).all()
    return {"transfer_id": tr.id, "route": tr.route, "events": [
        {"kind": e.kind, "at": now.minutes(e.at), "x": e.x, "y": e.y, "progress_km": e.progress_km,
         "remaining_km": e.remaining_km, "speed_kmh": e.speed_kmh, "eta": now.minutes(e.eta_at),
         "delay_min": e.delay_min, "note": e.note} for e in rows]}


def _action(tid: int, db: Session, user: User, fn, **kw) -> dict:  # noqa: ANN001
    with ops_write():
        tr = _get(db, tid)
        res = fn(db, tr=tr, user=user, now=sim_now(db), **kw)
        audit(db, user=user, action=f"transfer.{fn.__name__}", entity_type="transfer", entity_id=tr.id, detail=kw)
        db.commit()
        out = _out(db, tr, user)
        if res is not None and hasattr(res, "version"):
            out["proposed_plan"] = plan_summary(res)
        return out


@router.post("/{tid}/accept", summary="Hospital B accepts; proposes a schedule with an auto-buffer at predicted CT-ready")
def accept(tid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    return _action(tid, db, user, T.accept)


@router.post("/{tid}/patient-ready")
def patient_ready(tid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    return _action(tid, db, user, T.mark_ready)


@router.post("/{tid}/depart")
def depart(tid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    return _action(tid, db, user, T.depart)


@router.post("/{tid}/traffic", summary="Report a traffic hold for a simulated ambulance (demo / 'delayed transfer')")
def traffic(tid: int, body: TrafficReport, db: Session = Depends(get_db),
            user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> dict:
    return _action(tid, db, user, T.report_traffic, delay_min=body.delay_min)


@router.get("/{tid}/fhir", summary="FHIR R4-shaped resources for this transfer (mock integration)")
def fhir(tid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_CLINICAL))) -> dict:
    tr = _get(db, tid)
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
