"""Schedule versions: optimise (preview), approve, reject, rollback, validate, batching."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai import batching as B
from app.api.deps import IdempotencyKey, PageParams, ops_write, page, require, require_department_staff
from app.core.config import get_settings
from app.core.errors import NotFound
from app.core.permissions import Perm
from app.database.session import get_db
from app.models import QueueEntry, SchedulePlan, User
from app.scheduler.cpsat import Weights, optimize
from app.scheduler.state import build_state
from app.scheduler.types import Placement, Solution
from app.scheduler.validate import validate_solution
from app.schemas.requests import ApproveRequest, BatchingRequest, OptimizeRequest, RejectRequest, RollbackRequest
from app.services import idempotency as I
from app.services import schedule as S
from app.services.clock import sim_now

router = APIRouter(prefix="/scheduler", tags=["scheduler"])


@router.get("/plans")
def list_plans(params: PageParams = Depends(), status: str | None = None, kind: str | None = None,
               db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    now = sim_now(db)
    stmt = select(SchedulePlan).where(SchedulePlan.service_day == now.day)
    if status:
        stmt = stmt.where(SchedulePlan.status.in_(status.split(",")))
    if kind:
        stmt = stmt.where(SchedulePlan.kind == kind)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(SchedulePlan.version.desc()).limit(params.limit).offset(params.offset)).all()
    return page([S.plan_summary(p) for p in rows], total, params)


@router.get("/plans/active")
def get_active(db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    plan = S.active_plan(db, sim_now(db).day)
    if plan is None:
        raise NotFound("no active schedule")
    return S.plan_detail(db, plan)


@router.get("/plans/{plan_id}")
def get_plan(plan_id: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    plan = db.get(SchedulePlan, plan_id)
    if plan is None:
        raise NotFound("plan not found")
    return S.plan_detail(db, plan)


@router.get("/plans/{plan_id}/validate", summary="Independently re-validate a stored plan (no machine conflicts)")
def validate_plan(plan_id: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    plan = db.get(SchedulePlan, plan_id)
    if plan is None:
        raise NotFound("plan not found")
    now = sim_now(db)
    issues = []
    for m in {a.machine_id for a in plan.assignments}:
        seq = sorted((a for a in plan.assignments if a.machine_id == m), key=lambda a: a.planned_start_at)
        for a, b in zip(seq, seq[1:]):
            if b.planned_start_at < a.planned_end_at and not (a.locked and b.locked):
                gap = (a.planned_end_at - b.planned_start_at).total_seconds() / 60
                if gap > 0.11:
                    issues.append(f"{m}: exam {b.exam_id} starts {gap:.1f} min before exam {a.exam_id} ends")
    exams = [a.exam_id for a in plan.assignments]
    return {"plan_id": plan.id, "version": plan.version, "assignments": len(plan.assignments),
            "unique_exams": len(set(exams)) == len(exams), "machine_conflicts": issues, "valid": not issues,
            "content_hash": plan.content_hash, "checked_at_sim": now.label}


@router.post("/optimize", status_code=201, summary="Run CP-SAT on the current state and store a PROPOSED version")
def optimize_ep(body: OptimizeRequest, db: Session = Depends(get_db), user: User = Depends(require(Perm.OPTIMIZE))) -> dict:
    with ops_write():
        now = sim_now(db)
        weights = Weights(changeover=25) if body.batching else None
        plan = S.propose(db, user=user, now=now, kind="batching" if body.batching else "reoptimize", reason=body.reason,
                         weights=weights, quantile=body.quantile)
        db.commit()
        return S.plan_detail(db, plan)


@router.post("/plans/{plan_id}/approve", summary="Authorised human approval (optimistic concurrency + idempotency)")
def approve(plan_id: int, body: ApproveRequest, idem: str | None = IdempotencyKey, db: Session = Depends(get_db),
            user: User = Depends(require(Perm.APPROVE_SCHEDULE))) -> dict:
    with ops_write():
        payload = {"plan_id": plan_id, **body.model_dump()}
        cached = I.lookup(db, key=idem, user_id=user.id, scope="schedule.approve", payload=payload)
        if cached:
            return cached["body"] | {"idempotent_replay": True}
        plan = S.approve(db, plan_id=plan_id, user=user, expected_version=body.expected_active_version,
                         comment=body.comment, now=sim_now(db), idem_key=idem)
        out = S.plan_summary(plan)
        I.store(db, key=idem, user_id=user.id, scope="schedule.approve", payload=payload, status_code=200, body=out)
        db.commit()
        return out


@router.post("/plans/{plan_id}/reject")
def reject(plan_id: int, body: RejectRequest, idem: str | None = IdempotencyKey, db: Session = Depends(get_db),
           user: User = Depends(require(Perm.APPROVE_SCHEDULE))) -> dict:
    with ops_write():
        payload = {"plan_id": plan_id, **body.model_dump()}
        cached = I.lookup(db, key=idem, user_id=user.id, scope="schedule.reject", payload=payload)
        if cached:
            return cached["body"] | {"idempotent_replay": True}
        plan = S.reject(db, plan_id=plan_id, user=user, reason=body.reason, now=sim_now(db), idem_key=idem)
        out = S.plan_summary(plan)
        I.store(db, key=idem, user_id=user.id, scope="schedule.reject", payload=payload, status_code=200, body=out)
        db.commit()
        return out


@router.post("/plans/{plan_id}/rollback", summary="Restore a previous version as a NEW immutable version")
def rollback(plan_id: int, body: RollbackRequest, idem: str | None = IdempotencyKey, db: Session = Depends(get_db),
             user: User = Depends(require(Perm.APPROVE_SCHEDULE))) -> dict:
    with ops_write():
        payload = {"plan_id": plan_id, **body.model_dump()}
        cached = I.lookup(db, key=idem, user_id=user.id, scope="schedule.rollback", payload=payload)
        if cached:
            return cached["body"] | {"idempotent_replay": True}
        plan = S.rollback(db, target_plan_id=plan_id, user=user, expected_version=body.expected_active_version,
                          reason=body.reason, now=sim_now(db), idem_key=idem)
        out = S.plan_summary(plan)
        I.store(db, key=idem, user_id=user.id, scope="schedule.rollback", payload=payload, status_code=200, body=out)
        db.commit()
        return out


BATCH_WINDOW = 10
BATCH_WEIGHTS = Weights(changeover=60, wait=3, idle=1, disruption=0)


@router.post("/batching", summary="Smart batching of the next patients (wait rules enforced; proposal only if it helps)")
def batching(body: BatchingRequest, db: Session = Depends(get_db), user: User = Depends(require(Perm.OPTIMIZE))) -> dict:
    with ops_write():
        now = sim_now(db)
        state = build_state(db, now)
        s = get_settings()
        before = {m: [] for m in state.machines}
        for q in sorted(db.scalars(select(QueueEntry).where(QueueEntry.status == "waiting")).all(), key=lambda q: q.position):
            before.setdefault(q.machine_id, []).append(q.exam_id)
        sol = optimize(state.jobs, state.machines, now.minute, weights=BATCH_WEIGHTS,
                       time_limit=max(3.0, s.optimizer_time_limit_s), workers=s.optimizer_workers, window=BATCH_WINDOW,
                       deterministic=s.optimizer_deterministic, op_end=state.op_end)
        win_ids = {p.exam_id for p in sol.placements[: sol.window_size]}
        win_jobs = [j for j in state.jobs if j.exam_id in win_ids]
        report = B.compare(win_jobs, state.machines, {m: [k for k in v if k in win_ids] for m, v in before.items()},
                           Solution([p for p in sol.placements if p.exam_id in win_ids], sol.status), now.minute)
        report.update(window_patients=len(win_ids), solver_status=sol.status,
                      valid=not validate_solution(state.jobs, state.machines, sol, now.minute),
                      gain_found=report["changeover_saved_min"] > 0.05 and not report["wait_rule_violations"])
        report["explanation"] = (
            f"Re-sequencing the next {len(win_ids)} patients saves {report['changeover_saved_min']:.1f} changeover-min "
            "without exceeding any priority wait limit." if report["gain_found"] else
            "No batching gain available: grouping would delay patients more than it saves, or break a wait limit. "
            "Current sequence kept.")
        report["proposed_plan"] = None
        if body.apply_as_proposal and report["gain_found"]:
            plan = S.create_plan(db, state=state, sol=sol, kind="batching", user=user,
                                 reason=f"Smart batching: save {report['changeover_saved_min']:.1f} changeover-min")
            report["proposed_plan"] = S.plan_summary(plan)
            db.commit()
        return report


__all__ = ["router", "Placement", "Solution"]
