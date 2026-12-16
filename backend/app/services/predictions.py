"""Bridges DB entities and the duration predictor; stores predictions and tracks accuracy."""

from __future__ import annotations

import statistics
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app.ai.duration import DurationInput, DurationPrediction, reference_room, registry
from app.core import catalog as C
from app.models import EmergencyCase, ExaminationOrder, Patient, PredictionResult, ScanSession


def emergency_types(db: Session, exam_ids: list[int] | None = None) -> dict[int, str]:
    q = select(EmergencyCase.exam_id, EmergencyCase.emergency_type)
    if exam_ids is not None:
        q = q.where(EmergencyCase.exam_id.in_(exam_ids))
    return {e: t for e, t in db.execute(q).all()}


def iv_in_room_required(exam: ExaminationOrder, patient: Patient) -> bool:
    """Contrast exam without IV access and no prep-bay cannulation task -> IV is placed in the CT room."""
    has_bay_iv = any(t.kind == "iv_cannulation" for t in exam.prep_tasks)
    return bool(exam.contrast and not patient.iv_in_situ and not exam.is_emergency and not has_bay_iv)


def duration_input(exam: ExaminationOrder, patient: Patient, machine_id: str | None,
                   emergency_type: str | None = None) -> DurationInput:
    iv_in_room = iv_in_room_required(exam, patient)
    return DurationInput(protocol=exam.protocol_code, contrast=exam.contrast, mobility=patient.mobility,
                         category=patient.category if patient.category in ("OPD", "IPD", "ICU", "ER", "TRANSFER") else "OPD",
                         isolation=patient.isolation, machine_id=machine_id, iv_in_room=iv_in_room,
                         emergency_type=emergency_type, prior_room_min=patient.prior_room_min,
                         weight_kg=patient.weight_kg)


def sync_rooms(db: Session | None) -> None:
    """Bring the prediction models' room table in line with the database. A room added by another API process
    (or before a restart) is otherwise unknown here until this process next plans."""
    if db is None:
        return
    from app.scheduler.state import machine_specs  # it imports this module

    with db.no_autoflush:
        machine_specs(db)


def predict_exam(exam: ExaminationOrder, patient: Patient, machine_id: str | None,
                 emergency_type: str | None = None) -> DurationPrediction:
    if machine_id and reference_room(machine_id) is None:
        sync_rooms(object_session(exam))  # an unknown id: a room added elsewhere, or one that does not exist
    return registry.predict(duration_input(exam, patient, machine_id, emergency_type))


def refresh_estimates(exam: ExaminationOrder, patient: Patient, emergency_type: str | None = None) -> DurationPrediction:
    machine = exam.assigned_machine_id or C.lane_machine(exam.preferred_lane)
    if machine == "CT-1" and (patient.category == "ICU" or patient.mobility == "icu"):
        machine = "CT-2"
    pred = predict_exam(exam, patient, machine, emergency_type)
    exam.est_p50, exam.est_p80, exam.est_p90 = round(pred.p50, 2), round(pred.p80, 2), round(pred.p90, 2)
    return pred


def record(db: Session, *, exam: ExaminationOrder | None, pred: DurationPrediction, sim_at: datetime | None,
           inputs: dict) -> PredictionResult:
    row = PredictionResult(kind="duration", exam_id=exam.id if exam else None,
                           model_version_id=registry.active_version_id, model_label=pred.model, sim_at=sim_at,
                           inputs=inputs, p50=pred.p50, p80=pred.p80, p90=pred.p90, uncertainty=pred.uncertainty)
    db.add(row)
    return row


def close_actual(db: Session, exam_id: int, actual: float) -> None:
    row = db.scalars(select(PredictionResult).where(PredictionResult.kind == "duration",
                                                    PredictionResult.exam_id == exam_id)
                     .order_by(PredictionResult.id.desc()).limit(1)).first()
    if row is not None:
        row.actual = round(actual, 3)
        row.abs_error = round(abs(actual - row.p50), 3)


def recalibrate(db: Session, *, min_samples: int = 5, shrink: float = 10.0, min_spread_samples: int = 30) -> dict[str, dict]:
    """Per-protocol multiplicative calibration of the baseline from completed sessions (shrunk towards 1), then
    conformal P80/P90 spread factors once at least `min_spread_samples` sessions have completed.

    Ratios are taken against the *uncalibrated* prior, so repeated calls on the same data are idempotent.
    The report maps protocol → factor; the spread factors are under the "_spread" key.

    If the department applied an import of its own past room times (services.local_calibration), its factors are
    the starting point: live sessions shrink towards them instead of towards 1, a protocol with too few live
    sessions keeps the imported factor, and the imported spread holds until enough sessions have completed.
    """
    from sqlalchemy.orm import selectinload

    from app.ai.duration import BaselineDurationModel, baseline_spread
    from app.services.local_calibration import prior_calibration

    rows = db.execute(
        select(ScanSession, ExaminationOrder, Patient)
        .join(ExaminationOrder, ExaminationOrder.id == ScanSession.exam_id)
        .join(Patient, Patient.id == ExaminationOrder.patient_id)
        .where(ScanSession.status == "completed", ScanSession.total_room_min.is_not(None))
        .options(selectinload(ExaminationOrder.prep_tasks))
    ).all()
    base = registry.baseline
    prior = BaselineDurationModel(base.specs, calibration={}, history_weight=base.history_weight,
                                  model_sigma=base.model_sigma)
    em = emergency_types(db)
    by_proto: dict[str, list[float]] = {}
    history: list[tuple] = []
    for sess, ex, pat in rows:
        x = duration_input(ex, pat, sess.machine_id, em.get(ex.id))
        raw = prior.predict(x).p50
        if raw > 0 and sess.total_room_min:
            by_proto.setdefault(ex.protocol_code, []).append(sess.total_room_min / raw)
            history.append((x, sess.total_room_min))
    imported, imported_spread, imp = prior_calibration(db)
    factors, report = {}, {}
    for proto, f0 in imported.items():
        factors[proto] = f0
        report[proto] = {"n": 0, "factor": round(f0, 3), "from_import": True}
    for proto, ratios in by_proto.items():
        n = len(ratios)
        if n < min_samples:
            continue
        med = statistics.median(ratios)
        f0 = imported.get(proto, 1.0)
        f = max(0.8, min(1.25, f0 + (med - f0) * n / (n + shrink)))
        factors[proto] = f
        report[proto] = {"n": n, "median_ratio": round(med, 3), "factor": round(f, 3)}
    if imp is not None:
        report["_import"] = {"version_id": imp.id, "version": imp.version}
    spread: dict[float, float] = dict(imported_spread)
    if len(history) >= min_spread_samples:
        calibrated = BaselineDurationModel(base.specs, calibration=factors, history_weight=base.history_weight,
                                           model_sigma=base.model_sigma)
        spread = baseline_spread(calibrated, [x for x, _ in history], [y for _, y in history])
        report["_spread"] = {"n": len(history), "p80": round(spread[0.8], 4), "p90": round(spread[0.9], 4)}
    registry.set_calibration(factors, spread)
    return report


def accuracy(db: Session) -> dict:
    rows = db.execute(select(PredictionResult.p50, PredictionResult.p80, PredictionResult.p90, PredictionResult.actual,
                             PredictionResult.model_label)
                      .where(PredictionResult.kind == "duration", PredictionResult.actual.is_not(None))).all()
    if not rows:
        return {"n": 0}
    n = len(rows)
    mae = sum(abs(a - p50) for p50, _, _, a, _ in rows) / n
    bias = sum(a - p50 for p50, _, _, a, _ in rows) / n
    cov80 = sum(1 for _, p80, _, a, _ in rows if a <= p80) / n
    cov90 = sum(1 for _, _, p90, a, _ in rows if a <= p90) / n
    models = sorted({m for *_, m in rows})
    return {"n": n, "mae_p50_min": round(mae, 3), "bias_min": round(bias, 3), "coverage_p80": round(cov80, 3),
            "coverage_p90": round(cov90, 3), "models": models}
