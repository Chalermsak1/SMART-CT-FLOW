"""Shadow Mode: AI schedules evaluated against operations without committing anything."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import PageParams, page, require, require_department_staff
from app.core.errors import NotFound
from app.core.permissions import Perm
from app.database.session import SessionLocal, get_db
from app.models import ShadowResult, User
from app.schemas.requests import ShadowRun
from app.services import shadow as SH
from app.services.audit import audit

router = APIRouter(prefix="/shadow", tags=["shadow"])


@router.post("/run", status_code=201)
def run(body: ShadowRun, db: Session = Depends(get_db), user: User = Depends(require(Perm.RUN_SHADOW))) -> dict:
    read_db = SessionLocal()
    try:
        if body.mode == "live_snapshot":
            row = SH.run_live_shadow(strategy=body.strategy, user=user, read_db=read_db, write_db=db)
        else:
            row = SH.run_day_replay(user=user, read_db=read_db, write_db=db, prep_bay=body.prep_bay,
                                    lane_splitting=body.lane_splitting, eta_sync=body.eta_sync)
    finally:
        read_db.rollback()
        read_db.close()
    audit(db, user=user, action="shadow.run", entity_type="shadow", entity_id=row.id,
          detail={"mode": body.mode, "strategy": body.strategy})
    db.commit()
    return SH.shadow_dict(row)


@router.get("/results")
def results(params: PageParams = Depends(), db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    total = db.scalar(select(func.count()).select_from(ShadowResult))
    rows = db.scalars(select(ShadowResult).order_by(ShadowResult.id.desc()).limit(params.limit).offset(params.offset)).all()
    return page([SH.shadow_dict(r) for r in rows], total, params)


@router.get("/results/{rid}")
def result(rid: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    r = db.get(ShadowResult, rid)
    if r is None:
        raise NotFound("shadow result not found")
    return SH.shadow_dict(r) | {"alternative_schedule": r.alternative_schedule}


@router.get("/report", summary="Aggregate report across shadow runs (mean deltas, AI better/worse counts)")
def report(db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    rows = db.scalars(select(ShadowResult).order_by(ShadowResult.id)).all()
    lower_better = {"avg_wait_min", "p90_wait_min", "avg_door_to_ct_min", "idle_min", "overtime_min", "day_end_min",
                    "schedule_prediction_error_min", "operating_hours", "transfer_arrival_to_ct_min"}
    agg: dict[str, dict] = {}
    for r in rows:
        for k, v in r.comparison.items():
            if not isinstance(v, dict) or not isinstance(v.get("operational"), (int, float)) \
                    or not isinstance(v.get("shadow"), (int, float)):
                continue
            a = agg.setdefault(k, {"n": 0, "sum_operational": 0.0, "sum_shadow": 0.0, "ai_better": 0, "ai_worse": 0})
            a["n"] += 1
            a["sum_operational"] += v["operational"]
            a["sum_shadow"] += v["shadow"]
            diff = v["shadow"] - v["operational"]
            better = diff < -1e-9 if k in lower_better else diff > 1e-9
            worse = diff > 1e-9 if k in lower_better else diff < -1e-9
            a["ai_better"] += int(better)
            a["ai_worse"] += int(worse)
    metrics = {k: {"runs": a["n"], "mean_operational": round(a["sum_operational"] / a["n"], 3),
                   "mean_shadow": round(a["sum_shadow"] / a["n"], 3), "ai_better": a["ai_better"],
                   "ai_worse": a["ai_worse"], "lower_is_better": k in lower_better} for k, a in agg.items()}
    return {"runs": len(rows), "by_mode": {m: sum(1 for r in rows if r.mode == m) for m in {r.mode for r in rows}},
            "metrics": metrics, "committed_any": any(r.committed for r in rows),
            "note": "Shadow Mode never modifies the operational schedule; results are advisory."}
