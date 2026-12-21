"""Analytics: KPIs, process mining / bottlenecks, DES what-if simulation (Digital Twin)."""

from __future__ import annotations

import threading
from dataclasses import asdict

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require, require_department_staff
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound
from app.core.permissions import Perm
from app.database.session import get_db
from app.models import User
from app.schemas.requests import BenefitRunRequest, SimulateRequest
from app.services import analytics as A
from app.services.clock import sim_now
from app.simulation import benefit as B
from app.simulation import des as D

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/kpis")
def kpis(db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    now = sim_now(db)
    return {"sim_minute": now.minute, "clock": now.label, **A.kpis(db, now)}


@router.get("/referral-measures", summary="Today's referral measures from happened-at times (counts and minutes only)")
def referral_measures(db: Session = Depends(get_db), user: User = Depends(require(Perm.RUN_ANALYTICS))) -> dict:
    require_department_staff(user)
    from app.services.referral_measures import referral_measures as measures

    return measures(db, sim_now(db))


@router.get("/approval-measures", summary="Today's proposals, their outcomes and how long emergency routings waited for a decision (counts and minutes only)")
def approval_measures(db: Session = Depends(get_db), user: User = Depends(require(Perm.RUN_ANALYTICS))) -> dict:
    require_department_staff(user)
    from app.services.approval_measures import approval_measures as measures

    return measures(db, sim_now(db))


@router.get("/process-mining", summary="Stage durations vs targets and bottleneck detection from event timestamps")
def process_mining(window_min: float | None = Query(None, gt=0, le=24 * 60), category: str | None = None,
                   db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    now = sim_now(db)
    return A.process_mining(A.load_day(db, now), now, window_min=window_min, category=category)


@router.post("/simulate", summary="Discrete-event simulation: traditional vs AI-orchestrated flow (synthetic day)")
def simulate(body: SimulateRequest, _: User = Depends(require(Perm.RUN_ANALYTICS))) -> dict:
    cfg = D.DesConfig(n_patients=body.n_patients, emergencies=body.emergencies, prep_bay=body.prep_bay,
                      lane_splitting=body.lane_splitting, eta_sync=body.eta_sync, seed=body.seed,
                      contrast_bias=body.contrast_bias)
    out = D.compare(cfg)
    for k in ("traditional", "smart"):
        res: D.DesResult = out[k]
        out[k] = {"policy": res.policy, "metrics": res.metrics, "unserved": res.unserved,
                  "records": [asdict(r) for r in res.records] if body.include_records else None}
    return out


_benefit_run = threading.Lock()  # one study at a time: each uses several processes


def _benefit_view(study: dict, source: str) -> dict:
    out = B.public_view(study)
    out["meta"] = out["meta"] | {"source": source, "synthetic_profile_current": get_settings().synthetic_profile}
    return out


@router.get("/benefit", summary="Measured benefit: smart vs traditional over 200 synthetic days per scenario, "
                                "with 95% intervals and prediction coverage (stored study)")
def benefit(_: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    study = B.load_stored()
    if study is None:
        raise NotFound("No stored benefit study: run scripts/benefit_study.py")
    return _benefit_view(study, "stored")


@router.post("/benefit/run", summary="Re-run the benefit study on other seeds (up to 200 days per scenario)")
def benefit_run(body: BenefitRunRequest, _: User = Depends(require(Perm.RUN_ANALYTICS))) -> dict:
    if not _benefit_run.acquire(blocking=False):
        raise Conflict("A benefit study is already running; try again when it finishes")
    try:
        return _benefit_view(B.run_study(days=body.days, first_seed=body.first_seed), "live")
    finally:
        _benefit_run.release()
