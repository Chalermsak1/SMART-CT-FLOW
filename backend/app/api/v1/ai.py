"""AI: duration / ETA prediction, emergency demand forecast, model training and accuracy."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.ai import forecast as FC
from app.ai.duration import (
    BaselineDurationModel, DurationInput, QuantileGBMDurationModel, evaluate, load_model, registry, save_model,
    train_duration_model,
)
from app.ai.eta import internal_prep, predict_eta
from app.ai.training import operational_dataset, synthetic_dataset
from app.api.deps import ops_write, require
from app.core.config import get_settings
from app.core.errors import NotFound, ValidationFailed
from app.core.permissions import Perm
from app.database.session import get_db
from app.models import CTMachine, ExaminationOrder, ModelVersion, TransferCase, User
from app.schemas.requests import CalibrationImport, DurationRequest, EtaRequest, TrainRequest
from app.services import local_calibration as LC
from app.services import transfers as T
from app.services.audit import audit
from app.services.clock import sim_now
from app.services.predictions import accuracy, duration_input, emergency_types, recalibrate, sync_rooms

router = APIRouter(prefix="/ai", tags=["ai"])


def model_dict(m: ModelVersion) -> dict:
    return {"id": m.id, "name": m.name, "version": m.version, "algorithm": m.algorithm, "is_active": m.is_active,
            "trained_at": m.trained_at.isoformat(), "n_train": m.n_train, "n_test": m.n_test, "metrics": m.metrics,
            "params": m.params, "notes": m.notes}


@router.post("/predict/duration", summary="Room-occupancy duration P50/P80/P90 with component breakdown")
def predict_duration(body: DurationRequest, db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    sync_rooms(db)  # a room added by another API process
    if body.exam_id is not None:
        ex = db.get(ExaminationOrder, body.exam_id)
        if ex is None:
            raise NotFound("examination not found")
        et = emergency_types(db, [ex.id]).get(ex.id)
        out = {}
        for m in db.scalars(select(CTMachine.id).order_by(CTMachine.id)).all():
            x = duration_input(ex, ex.patient, m, et)
            try:
                out[m] = registry.predict(x).as_dict()
            except ValueError as exc:
                out[m] = {"error": str(exc)}
        return {"exam_id": ex.id, "by_machine": out, "active_model": _active_label()}
    if body.protocol is None:
        raise ValidationFailed("provide exam_id or protocol")
    x = DurationInput(**body.model_dump(exclude={"exam_id"}))
    try:
        x.validate()
    except ValueError as exc:
        raise ValidationFailed(str(exc)) from None
    pred = registry.predict(x)
    return {**pred.as_dict(), "input": body.model_dump(exclude={"exam_id"}), "active_model": _active_label()}


def _calibration_info() -> dict:
    """How the active duration model's P50/P80/P90 are calibrated (shown beside the live coverage)."""
    a = registry.active
    if isinstance(a, QuantileGBMDurationModel):
        return {"model": a.label, "method": "split-conformal on a held-out calibration set (at training)",
                "factors": {f"p{int(q * 100)}": f for q, f in sorted(a.calibration.items())}}
    b = registry.baseline
    method = ("per-protocol median + conformal P80/P90 spread, refitted from completed scans" if b.spread
              else "per-protocol median from completed scans; P80/P90 spread not yet fitted (needs 30 completed scans)")
    return {"model": b.label, "method": method, "protocols_calibrated": len(b.calibration),
            "factors": {f"p{int(q * 100)}": round(f, 4) for q, f in sorted(b.spread.items())}}


def _active_label() -> str:
    a = registry.active
    return getattr(a, "label", None) or getattr(a, "name", "baseline")


@router.post("/predict/eta", summary="Arrival ETA and CT-ready time (simulated GPS / traffic)")
def predict_eta_ep(body: EtaRequest, db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    now = sim_now(db)
    if body.transfer_id is not None:
        tr = db.get(TransferCase, body.transfer_id)
        if tr is None:
            raise NotFound("transfer not found")
        p = T.eta_for(db, tr, now)
        return {"transfer_id": tr.id, **p.as_dict()}
    if body.distance_km is None:
        raise ValidationFailed("provide transfer_id or distance_km")
    if body.progress_km > body.distance_km:
        raise ValidationFailed("progress_km cannot exceed distance_km")
    prep = internal_prep(pre_registered=body.pre_registered, contrast=body.contrast, iv_in_situ=body.iv_in_situ)
    departed = now.minute - body.departed_minutes_ago if body.departed_minutes_ago is not None else None
    p = predict_eta(now=now.minute, distance_km=body.distance_km, progress_km=body.progress_km, departed_at=departed,
                    planned_departure=now.minute + body.planned_departure_in_min,
                    observed_speed_km_per_min=body.observed_speed_kmh / 60 if body.observed_speed_kmh else None,
                    reported_delay_remaining_min=body.reported_delay_min, prep=prep)
    return p.as_dict()


@router.get("/forecast/emergencies", summary="Hourly emergency demand forecast + recommended CT buffers")
def forecast(hours: int = Query(12, ge=1, le=48), db: Session = Depends(get_db),
             _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    now = sim_now(db)
    hist = FC.synthetic_history()
    _, _, shape = FC.history_shape()
    f = FC.SeasonalPoissonForecaster()
    f.fit(hist)
    start_idx = now.day.weekday() * 24 + int(now.minute // 60)  # hour-of-week (history starts Monday 00:00)
    lams = f.forecast(start_idx, hours)
    recs = FC.recommend_buffers(lams, int(now.minute // 60))
    return {"model": f.name, "start_hour": int(now.minute // 60), "expected_total": round(float(lams.sum()), 2),
            "hours": [r.__dict__ for r in recs], "backtest": FC.backtest(hist),
            "note": f"Trained on 8 weeks of synthetic hourly emergency arrivals; {shape}. Volumes are synthetic."}


@router.get("/models")
def list_models(db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    rows = db.scalars(select(ModelVersion).order_by(ModelVersion.id.desc())).all()
    return {"active": {"label": _active_label(), "version_id": registry.active_version_id,
                       "calibration": registry.baseline.calibration},
            "models": [model_dict(m) for m in rows]}


@router.post("/models/train", status_code=201, summary="Train quantile GBM duration models (P50/P80/P90)")
def train(body: TrainRequest, db: Session = Depends(get_db), user: User = Depends(require(Perm.TRAIN_MODELS))) -> dict:
    xs, ys = synthetic_dataset(body.samples, body.seed)
    n_ops = 0
    if body.include_operational_history:
        ox, oy = operational_dataset(db)
        n_ops = len(ox)
        xs, ys = xs + ox, np.concatenate([ys, oy]) if n_ops else ys
    count = db.scalars(select(ModelVersion).where(ModelVersion.name == "duration")).all()
    version = f"v{len(count) + 1}"
    try:
        model, metrics = train_duration_model(xs, ys, algorithm=body.algorithm, seed=body.seed,
                                              label=f"duration-{body.algorithm}-{version}")
    except ValueError as exc:
        raise ValidationFailed(str(exc)) from None
    path = Path(get_settings().model_dir) / f"duration_{body.algorithm}_{version}.joblib"
    save_model(model, path)
    mv = ModelVersion(name="duration", version=version, algorithm=body.algorithm, n_train=metrics["n_train"],
                      n_test=metrics["n_test"], metrics=metrics, artifact_path=str(path), created_by=user.id,
                      params={"samples": body.samples, "seed": body.seed, "operational_rows": n_ops})
    db.add(mv)
    db.flush()
    if body.activate:
        _activate(db, mv, model)
    audit(db, user=user, action="model.train", entity_type="model", entity_id=mv.id,
          detail={"algorithm": body.algorithm, "mae_improvement_pct": metrics["mae_improvement_pct"]})
    db.commit()
    return model_dict(mv)


def _activate(db: Session, mv: ModelVersion, model=None) -> None:  # noqa: ANN001
    db.execute(update(ModelVersion).where(ModelVersion.name == mv.name).values(is_active=False))
    mv.is_active = True
    registry.activate(model or load_model(Path(mv.artifact_path)), mv.id)
    LC.sync_active_model(db)  # an imported adjustment fitted against this version comes back with it


@router.post("/models/baseline/activate", summary="Revert to the transparent baseline model")
def activate_baseline(db: Session = Depends(get_db), user: User = Depends(require(Perm.TRAIN_MODELS))) -> dict:
    with ops_write():
        db.execute(update(ModelVersion).where(ModelVersion.name == "duration").values(is_active=False))
        registry.activate(registry.baseline, None)
        audit(db, user=user, action="model.activate", entity_type="model", entity_id="baseline")
        db.commit()
        return {"active": "baseline"}


@router.post("/models/{model_id}/activate")
def activate(model_id: int, db: Session = Depends(get_db), user: User = Depends(require(Perm.TRAIN_MODELS))) -> dict:
    with ops_write():
        mv = db.get(ModelVersion, model_id)
        if mv is None or not mv.artifact_path or not Path(mv.artifact_path).exists():
            raise NotFound("model (or its artifact) not found")
        _activate(db, mv)
        audit(db, user=user, action="model.activate", entity_type="model", entity_id=mv.id)
        db.commit()
        return model_dict(mv)


@router.post("/models/recalibrate", summary="Re-fit per-protocol calibration of the baseline from completed sessions")
def recalibrate_ep(db: Session = Depends(get_db), user: User = Depends(require(Perm.TRAIN_MODELS))) -> dict:
    with ops_write():
        report = recalibrate(db)
        audit(db, user=user, action="model.recalibrate", entity_type="model", entity_id="baseline", detail=report)
        db.commit()
        return {"calibration": registry.baseline.calibration, "report": report,
                "spread": {f"p{int(q * 100)}": f for q, f in sorted(registry.baseline.spread.items())}}


@router.get("/accuracy", summary="Live prediction accuracy (predicted vs actual room time)")
def accuracy_ep(db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    out = accuracy(db)
    out["targets"] = {"p80": 0.8, "p90": 0.9}
    out["calibration"] = _calibration_info()
    xs, ys = synthetic_dataset(600, seed=4242)
    out["synthetic_holdout"] = {"baseline": evaluate(BaselineDurationModel().predict, xs, ys),
                                "active": evaluate(registry.predict, xs, ys), "active_model": _active_label()}
    return out


# --- Tune predictions with the department's own past room times --------------------------------------------------
CSV_HEADERS = {"content-disposition": "attachment; filename=ct_room_times.csv"}


@router.get("/calibration-import/template", response_class=PlainTextResponse,
            summary="CSV layout for past room times (no identifiers)")
def calibration_template(_: User = Depends(require(Perm.READ_OPERATIONS))) -> PlainTextResponse:
    return PlainTextResponse(LC.TEMPLATE, media_type="text/csv", headers=CSV_HEADERS)


@router.get("/calibration-import/sample", response_class=PlainTextResponse,
            summary="A synthetic example export (made-up department, no real patients)")
def calibration_sample(rows: int = Query(400, ge=LC.MIN_ROWS, le=2000), seed: int = Query(11, ge=0, le=10_000),
                       _: User = Depends(require(Perm.READ_OPERATIONS))) -> PlainTextResponse:
    return PlainTextResponse(LC.sample_csv(rows, seed), media_type="text/csv",
                             headers={"content-disposition": "attachment; filename=ct_room_times_synthetic.csv"})


@router.post("/calibration-import/preview", summary="Fit on the earlier 70%, check on the later 30% (nothing saved)")
def calibration_preview(body: CalibrationImport, _: User = Depends(require(Perm.RUN_ANALYTICS))) -> dict:
    return LC.preview(body.csv)


@router.post("/calibration-import/apply", status_code=201,
             summary="Apply the fit as the starting point of the live baseline calibration")
def calibration_apply(body: CalibrationImport, db: Session = Depends(get_db),
                      user: User = Depends(require(Perm.TRAIN_MODELS))) -> dict:
    with ops_write():
        out = LC.apply(db, body.csv, user=user, note=body.note)
        db.commit()
        return out


@router.get("/calibration-import", summary="The applied import, if any")
def calibration_active(db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_OPERATIONS))) -> dict | None:
    return LC.summary(LC.active(db))


@router.delete("/calibration-import/active", summary="Stop using the applied import (live calibration only)")
def calibration_remove(db: Session = Depends(get_db), user: User = Depends(require(Perm.TRAIN_MODELS))) -> dict:
    with ops_write():
        removed = LC.remove(db, user=user)
        db.commit()
        return {"removed": removed, "calibration": registry.baseline.calibration}
