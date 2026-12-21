"""Simulation clock / scenario control (synthetic environment only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import not_in_clinical_build, ops_write, require
from app.core.permissions import Perm
from app.database.session import get_db
from app.models import SimState, User
from app.schemas.requests import AdvanceRequest, ResetRequest, SpeedRequest
from app.services.audit import audit
from app.services.clock import sim_now
from app.services.notifications import dispatch_pending
from app.simulation.engine import engine
from app.simulation.scenarios import SCENARIOS, reset_day

router = APIRouter(prefix="/simulation", tags=["simulation"])


def _state(db: Session) -> dict:
    st = db.get(SimState, 1)
    now = sim_now(db)
    return {"service_day": now.day.isoformat(), "sim_minute": round(now.minute, 3), "clock": now.label,
            "running": st.running, "speed": st.speed, "scenario": st.scenario, "seed": st.seed,
            "n_patients": st.n_patients, "lane_assist": st.lane_assist, "engine_ticks": engine.ticks,
            "engine_error": engine.last_error, "script_pending": sum(1 for s in (st.script or []) if not s.get("done"))}


@router.get("/state")
def state(db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    return _state(db)


@router.get("/scenarios")
def scenarios(_: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    return {k: {"description": v["description"], "patients": v.get("n", 95)} for k, v in SCENARIOS.items()}


@router.post("/start", dependencies=[Depends(not_in_clinical_build)])
def start(db: Session = Depends(get_db), user: User = Depends(require(Perm.CONTROL_SIMULATION))) -> dict:
    with ops_write():
        db.get(SimState, 1).running = True
        audit(db, user=user, action="simulation.start", entity_type="simulation", entity_id=1)
        db.commit()
        return _state(db)


@router.post("/pause", dependencies=[Depends(not_in_clinical_build)])
def pause(db: Session = Depends(get_db), user: User = Depends(require(Perm.CONTROL_SIMULATION))) -> dict:
    with ops_write():
        db.get(SimState, 1).running = False
        audit(db, user=user, action="simulation.pause", entity_type="simulation", entity_id=1)
        db.commit()
        return _state(db)


@router.put("/speed", dependencies=[Depends(not_in_clinical_build)])
def speed(body: SpeedRequest, db: Session = Depends(get_db), user: User = Depends(require(Perm.CONTROL_SIMULATION))) -> dict:
    with ops_write():
        db.get(SimState, 1).speed = body.speed
        audit(db, user=user, action="simulation.speed", entity_type="simulation", entity_id=1, detail={"speed": body.speed})
        db.commit()
        return _state(db)


@router.post("/advance", dependencies=[Depends(not_in_clinical_build)], summary="Advance the simulated clock deterministically by N minutes")
def advance(body: AdvanceRequest, db: Session = Depends(get_db), user: User = Depends(require(Perm.CONTROL_SIMULATION))) -> dict:
    with ops_write():
        engine.advance(db, body.minutes, step=0.25)
        dispatch_pending(db)
        audit(db, user=user, action="simulation.advance", entity_type="simulation", entity_id=1,
              detail={"minutes": body.minutes})
        db.commit()
        return _state(db)


@router.post("/reset", dependencies=[Depends(not_in_clinical_build)], summary="Regenerate the synthetic day for a scenario (wipes operational data)")
def reset(body: ResetRequest, db: Session = Depends(get_db), user: User = Depends(require(Perm.CONTROL_SIMULATION))) -> dict:
    with ops_write():
        info = reset_day(db, scenario=body.scenario, seed=body.seed, n_patients=body.n_patients,
                         start_minute=body.start_minute, running=body.running)
        audit(db, user=user, action="simulation.reset", entity_type="simulation", entity_id=1, detail=info)
        db.commit()
        return {**info, "state": _state(db)}
