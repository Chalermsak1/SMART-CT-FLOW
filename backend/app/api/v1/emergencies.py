"""Emergency intake, what-if routing preview and approval."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import IdempotencyKey, PageParams, ops_write, page, require, require_department_staff
from app.core.config import get_settings
from app.core.errors import NotFound
from app.core.permissions import Perm
from app.database.session import SessionLocal, get_db
from app.models import EmergencyCase, SchedulePlan, User
from app.core.errors import Forbidden
from app.core.permissions import has_perm
from app.schemas.requests import (
    ApproveRequest, EmergencyCreate, EmergencyEta, EmergencyPreview, EmergencyReadiness, EmergencyStandDown,
    EmergencyWhatIf, RejectRequest,
)
from app.services import emergency as E
from app.services import idempotency as I
from app.services import schedule as S
from app.services.clock import sim_now

router = APIRouter(prefix="/emergencies", tags=["emergencies"])


def _get(db: Session, case_id: int) -> EmergencyCase:
    c = db.get(EmergencyCase, case_id)
    if c is None:
        raise NotFound("emergency case not found")
    return c


def _with_plan(db: Session, case: EmergencyCase) -> dict:
    now = sim_now(db)
    d = E.emergency_dict(case, now)
    if case.proposed_plan_id:
        plan = db.get(SchedulePlan, case.proposed_plan_id)
        d["proposed_plan"] = S.plan_summary(plan) | {"changes": plan.changes}
    return d


@router.post("/what-if", summary="Dry-run routing preview for a hypothetical emergency (nothing is persisted)")
def what_if(body: EmergencyWhatIf, user: User = Depends(require(Perm.CREATE_EMERGENCY))) -> dict:
    s = get_settings()
    saved = s.optimizer_time_limit_s
    with ops_write():
        db = SessionLocal()
        try:
            s.optimizer_time_limit_s = min(saved, 1.2)
            now = sim_now(db)
            case, _plan = E.create_emergency(db, user=user, emergency_type=body.emergency_type, now=now,
                                             mobility=body.mobility, weight_kg=body.weight_kg, eta_min=body.eta_min,
                                             source=body.source, iv_in_situ=body.iv_in_situ,
                                             contrast_screened=body.contrast_screened,
                                             egfr_available=body.egfr_available)
            analysis = dict(case.analysis)
            recommended = {"machine_id": case.recommended_machine_id, "door_to_ct_min": case.predicted_door_to_ct}
            options = []
            for o in analysis["options"]:
                if not o["compatible"]:
                    options.append({"machine_id": o["machine_id"], "compatible": False, "reason": o["reason"]})
                    continue
                p = E.preview(db, case=case, user=user, now=now, force_machine=o["machine_id"])
                options.append({"machine_id": o["machine_id"], "compatible": True,
                                "door_to_ct_min": case.predicted_door_to_ct, "room_in": case.analysis["optimizer_room_in"],
                                "scan_start": case.analysis["optimizer_scan_start"], "analysis": o,
                                "changes": p.changes, "solver": p.solver})
            feasible = [o for o in options if o["compatible"]]
            return {"dry_run": True, "now": now.minute, "case_type": analysis["case_type"],
                    "recommended_machine": recommended["machine_id"],
                    "recommended_door_to_ct_min": recommended["door_to_ct_min"],
                    "rationale": analysis["rationale"], "options": options,
                    "best_door_to_ct_min": min((o["door_to_ct_min"] for o in feasible), default=None),
                    "note": "Preview only. Nothing was saved; confirm with POST /emergencies then approve the plan."}
        finally:
            s.optimizer_time_limit_s = saved
            db.rollback()
            db.close()


@router.post("", status_code=201, summary="Register an emergency; returns the routing PROPOSAL (approval required)")
def create(body: EmergencyCreate, idem: str | None = IdempotencyKey, db: Session = Depends(get_db),
           user: User = Depends(require(Perm.CREATE_EMERGENCY))) -> dict:
    with ops_write():
        payload = body.model_dump()
        cached = I.lookup(db, key=idem, user_id=user.id, scope="emergency.create", payload=payload)
        if cached:
            return cached["body"] | {"idempotent_replay": True}
        case, _plan = E.create_emergency(db, user=user, emergency_type=body.emergency_type, now=sim_now(db),
                                         mobility=body.mobility, weight_kg=body.weight_kg, isolation=body.isolation,
                                         note=body.note, force_machine=body.force_machine, eta_min=body.eta_min,
                                         source=body.source, iv_in_situ=body.iv_in_situ,
                                         contrast_screened=body.contrast_screened, egfr_available=body.egfr_available)
        db.flush()
        out = _with_plan(db, case)
        I.store(db, key=idem, user_id=user.id, scope="emergency.create", payload=payload, status_code=201, body=out)
        db.commit()
        return out


@router.get("")
def list_cases(params: PageParams = Depends(), status: str | None = None, db: Session = Depends(get_db),
               user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    now = sim_now(db)
    stmt = select(EmergencyCase)
    if status:
        stmt = stmt.where(EmergencyCase.status.in_(status.split(",")))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(EmergencyCase.door_at.desc()).limit(params.limit).offset(params.offset)).all()
    return page([E.emergency_dict(c, now) for c in rows], total, params)


@router.get("/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    return _with_plan(db, _get(db, case_id))


@router.post("/{case_id}/preview", summary="Re-compute the routing proposal (optionally forcing a machine)")
def preview(case_id: int, body: EmergencyPreview, db: Session = Depends(get_db),
            user: User = Depends(require(Perm.CREATE_EMERGENCY))) -> dict:
    with ops_write():
        case = _get(db, case_id)
        E.preview(db, case=case, user=user, now=sim_now(db), force_machine=body.force_machine)
        db.commit()
        return _with_plan(db, case)


@router.post("/{case_id}/approve", summary="Approve the current routing proposal (authorised staff only)")
def approve(case_id: int, body: ApproveRequest, idem: str | None = IdempotencyKey, db: Session = Depends(get_db),
            user: User = Depends(require(Perm.APPROVE_SCHEDULE))) -> dict:
    with ops_write():
        payload = {"case_id": case_id, **body.model_dump()}
        cached = I.lookup(db, key=idem, user_id=user.id, scope="emergency.approve", payload=payload)
        if cached:
            return cached["body"] | {"idempotent_replay": True}
        case = _get(db, case_id)
        if not case.proposed_plan_id:
            raise NotFound("no routing proposal to approve")
        S.approve(db, plan_id=case.proposed_plan_id, user=user, expected_version=body.expected_active_version,
                  comment=body.comment, now=sim_now(db), idem_key=idem)
        out = _with_plan(db, case)
        I.store(db, key=idem, user_id=user.id, scope="emergency.approve", payload=payload, status_code=200, body=out)
        db.commit()
        return out


@router.post("/{case_id}/reject")
def reject(case_id: int, body: RejectRequest, db: Session = Depends(get_db),
           user: User = Depends(require(Perm.APPROVE_SCHEDULE))) -> dict:
    with ops_write():
        case = _get(db, case_id)
        if not case.proposed_plan_id:
            raise NotFound("no routing proposal to reject")
        S.reject(db, plan_id=case.proposed_plan_id, user=user, reason=body.reason, now=sim_now(db))
        db.commit()
        return _with_plan(db, case)


@router.post("/{case_id}/arrived", summary="Pre-alerted patient is at the ED door (door-to-CT is measured from now)")
def arrived(case_id: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.CREATE_EMERGENCY))) -> dict:
    with ops_write():
        case = _get(db, case_id)
        now = sim_now(db)
        if case.status not in E.ACTIVE:
            raise NotFound(f"{case.code} is {case.status}")
        E.mark_arrived(db, case, now=now, at=now.minute, user=user)
        db.commit()
        return _with_plan(db, case)


@router.post("/{case_id}/eta", summary="Update the expected arrival of a pre-alerted patient")
def eta(case_id: int, body: EmergencyEta, db: Session = Depends(get_db),
        user: User = Depends(require(Perm.CREATE_EMERGENCY))) -> dict:
    with ops_write():
        case = _get(db, case_id)
        E.update_eta(db, case, eta_min=body.eta_min, now=sim_now(db), user=user)
        db.commit()
        return _with_plan(db, case)


@router.post("/{case_id}/readiness/{kind}", summary="Report a CT-readiness item done, or waive the kidney-function wait")
def readiness(case_id: int, kind: str, body: EmergencyReadiness, db: Session = Depends(get_db),
              user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    # Reporting an item: ED or CT staff (emergency or preparation rights). Waiving the eGFR wait is a clinical
    # decision: radiologists (and admins) only.
    needed = Perm.SET_PRIORITY if body.action == "waive" else None
    if needed is not None and not has_perm(user.role, needed):
        raise Forbidden(f"Role '{user.role}' may not waive a readiness check; a radiologist decides")
    if needed is None and not (has_perm(user.role, Perm.CREATE_EMERGENCY) or has_perm(user.role, Perm.UPDATE_PREP)):
        raise Forbidden(f"Role '{user.role}' may not update emergency readiness")
    with ops_write():
        case = _get(db, case_id)
        E.update_readiness(db, case, kind=kind, action=body.action, note=body.note, now=sim_now(db), user=user)
        db.commit()
        return _with_plan(db, case)


@router.post("/{case_id}/stand-down", summary="The announced patient will not come: release the held room")
def stand_down(case_id: int, body: EmergencyStandDown, db: Session = Depends(get_db),
               user: User = Depends(require(Perm.CREATE_EMERGENCY))) -> dict:
    with ops_write():
        case = _get(db, case_id)
        E.stand_down(db, case, reason=body.reason, now=sim_now(db), user=user)
        db.commit()
        return _with_plan(db, case)
