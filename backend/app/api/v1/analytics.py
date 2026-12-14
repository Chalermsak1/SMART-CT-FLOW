"""Analytics: KPIs, process mining / bottlenecks, DES what-if simulation (Digital Twin)."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require
from app.core.permissions import Perm
from app.database.session import get_db
from app.models import User
from app.schemas.requests import SimulateRequest
from app.services import analytics as A
from app.services.clock import sim_now
from app.simulation import des as D

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/kpis")
def kpis(db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    now = sim_now(db)
    return {"sim_minute": now.minute, "clock": now.label, **A.kpis(db, now)}


@router.get("/process-mining", summary="Stage durations vs targets and bottleneck detection from event timestamps")
def process_mining(window_min: float | None = Query(None, gt=0, le=24 * 60), category: str | None = None,
                   db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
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
