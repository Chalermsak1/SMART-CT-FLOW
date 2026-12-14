"""Duration (P50/P80/P90), ETA / CT-ready, emergency demand forecast, model training."""

from __future__ import annotations

import numpy as np
import pytest

from app.ai import forecast as FC
from app.ai.duration import BaselineDurationModel, DurationInput, evaluate, train_duration_model
from app.ai.eta import internal_prep, predict_eta
from app.ai.training import synthetic_dataset
from app.core import catalog as C

M = BaselineDurationModel(C.default_machine_specs())


@pytest.mark.parametrize("proto", list(C.PROTOCOLS))
def test_quantiles_are_ordered_and_components_explain_total(proto):
    contrast = C.PROTOCOLS[proto]["contrast_policy"] == "always"
    p = M.predict(DurationInput(proto, contrast, "wheelchair", "IPD", machine_id="CT-2"))
    assert 0 < p.p50 <= p.p80 <= p.p90
    comps = p.as_dict()["components"]
    assert len(comps) >= 3 and p.uncertainty > 0
    assert {c["phase"] for c in comps} >= {"pre_scan", "scan", "turnover"}
    assert sum(c["median"] for c in comps) <= p.p50 * 1.02  # sum of medians <= median of the sum (right skew)


def test_duration_reflects_patient_complexity():
    amb = M.predict(DurationInput("chest", False, "ambulatory", "OPD", machine_id="CT-2"))
    icu = M.predict(DurationInput("chest", False, "icu", "ICU", machine_id="CT-2"))
    iso = M.predict(DurationInput("chest", False, "stretcher", "IPD", isolation=True, machine_id="CT-2"))
    assert icu.p50 > amb.p50 + 5 and iso.p50 > amb.p50 + 5
    trauma = M.predict(DurationInput("abdomen", True, "stretcher", "ER", machine_id="CT-2", emergency_type="trauma"))
    plain = M.predict(DurationInput("abdomen", True, "stretcher", "ER", machine_id="CT-2"))
    assert trauma.p50 > plain.p50


def test_baseline_calibration_learns_from_history():
    """The catalogue prior is deliberately not tuned to the hidden truth; calibration from history fixes bias."""
    fit_x, fit_y = synthetic_dataset(400, seed=5)
    xs, ys = synthetic_dataset(2000, seed=99)
    m = BaselineDurationModel(C.default_machine_specs())
    prior = evaluate(m.predict, xs, ys)
    m.calibration = {p: float(np.median([y / m.predict(x).p50 for x, y in zip(fit_x, fit_y) if x.protocol == p]))
                     for p in C.PROTOCOLS}
    cal = evaluate(m.predict, xs, ys)
    assert cal["mae_p50"] < prior["mae_p50"] and cal["pinball_p80"] < prior["pinball_p80"]
    assert 0.75 <= cal["coverage_p80"] <= 0.9 and 0.85 <= cal["coverage_p90"] <= 0.97, cal


def test_live_recalibration_is_idempotent(day, db):
    from app.ai.duration import registry
    from app.services.predictions import recalibrate

    first = recalibrate(db)
    f1 = dict(registry.baseline.calibration)
    recalibrate(db)
    assert registry.baseline.calibration == f1 and first  # same data -> same factors (no compounding)


def test_trained_quantile_model_beats_or_matches_baseline():
    xs, ys = synthetic_dataset(2500, seed=3)
    model, metrics = train_duration_model(xs, ys, seed=3)
    assert metrics["model"]["mae_p50"] <= metrics["baseline"]["mae_p50"] * 1.05, metrics
    p = model.predict(DurationInput("cta", True, "stretcher", "ER", machine_id="CT-1", emergency_type="stroke"))
    assert p.p50 <= p.p80 <= p.p90


def test_eta_ct_ready_is_arrival_plus_internal_prep():
    prep = internal_prep(pre_registered=True, contrast=True, iv_in_situ=False)
    e = predict_eta(now=600, distance_km=24, progress_km=8, departed_at=585, planned_departure=585, prep=prep)
    assert e.arrival_low <= e.arrival_p50 <= e.arrival_high
    assert abs(e.ct_ready_p50 - (e.arrival_p50 + prep.total)) < 1e-6
    assert e.ct_ready_p50 <= e.ct_ready_p80 <= e.ct_ready_p90
    manual = internal_prep(pre_registered=False, contrast=True, iv_in_situ=False)
    assert manual.total > prep.total  # manual registration is slower than FHIR pre-registration


def test_eta_responds_to_traffic_speed_and_departure():
    prep = internal_prep(pre_registered=True, contrast=False, iv_in_situ=True)
    base = predict_eta(now=600, distance_km=24, progress_km=8, departed_at=585, planned_departure=585, prep=prep)
    slow = predict_eta(now=600, distance_km=24, progress_km=8, departed_at=585, planned_departure=585,
                       observed_speed_km_per_min=0.25, prep=prep)
    held = predict_eta(now=600, distance_km=24, progress_km=8, departed_at=585, planned_departure=585,
                       reported_delay_remaining_min=12, prep=prep)
    assert slow.arrival_p50 > base.arrival_p50 and held.arrival_p50 >= base.arrival_p50 + 11.9
    waiting = predict_eta(now=600, distance_km=24, progress_km=0, departed_at=None, planned_departure=630, prep=prep)
    assert waiting.arrival_p50 > 630 and waiting.phase == "not_departed"
    arrived = predict_eta(now=600, distance_km=24, progress_km=24, departed_at=560, planned_departure=560,
                          arrived_at=598, prep=prep)
    assert arrived.phase == "arrived" and arrived.ct_ready_p50 == pytest.approx(598 + prep.total)


def test_emergency_forecast_and_buffers():
    hist = FC.synthetic_history()
    f = FC.SeasonalPoissonForecaster()
    f.fit(hist)
    lam = f.forecast(10, 12)
    assert lam.shape == (12,) and np.all(lam > 0)
    recs = FC.recommend_buffers(lam, 10)
    assert all(r.p90_count >= int(r.expected) for r in recs)
    bt = FC.backtest(hist)
    assert bt["mae_model"] <= bt["mae_naive_last_week"]


def test_prediction_endpoints(day, api):
    r = api("analyst", "POST", "ai/predict/duration", json={"protocol": "brain", "mobility": "ambulatory"})
    assert r.status_code == 200 and r.json()["p50"] > 0
    ex = api("radtech", "GET", "examinations?status=scheduled&limit=1").json()["items"][0]
    r = api("radtech", "POST", "ai/predict/duration", json={"exam_id": ex["id"]})
    assert set(r.json()["by_machine"]) == {"CT-1", "CT-2"}
    r = api("analyst", "POST", "ai/predict/eta", json={"distance_km": 20, "progress_km": 5, "departed_minutes_ago": 10})
    assert r.status_code == 200 and r.json()["ct_ready_p90"] >= r.json()["ct_ready_p50"]
    assert api("analyst", "GET", "ai/forecast/emergencies?hours=6").json()["hours"]
    acc = api("analyst", "GET", "ai/accuracy").json()
    assert acc["n"] > 0 and "synthetic_holdout" in acc  # live predictions were closed against actuals


def test_train_and_activate_model_via_api(day, api):
    r = api("analyst", "POST", "ai/models/train", json={"samples": 1200, "activate": True})
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["is_active"] and m["metrics"]["n_test"] > 0
    assert api("analyst", "GET", "ai/models").json()["active"]["version_id"] == m["id"]
    assert api("analyst", "POST", "ai/predict/duration", json={"protocol": "chest"}).json()["model"].startswith("duration-")
    assert api("analyst", "POST", "ai/models/baseline/activate").status_code == 200
