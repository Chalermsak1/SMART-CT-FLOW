"""Empirical profiles: aggregate statistics from public data that make the synthetic generator more realistic.

Only derived aggregates are committed (app/simulation/profile_data); raw public files are downloaded by the
derive scripts into backend/.cache and never committed.
"""

from __future__ import annotations

import numpy as np
import pytest

from app.ai import forecast as FC
from app.datasets import nhamcs as N
from app.simulation import empirical as E
from app.simulation.synthetic import AGE_BANDS, generate_emergencies


def _records(rows: list[dict]) -> dict[str, np.ndarray]:
    keys = rows[0].keys()
    return {k: np.array([r[k] for r in rows]) for k in keys}


def _row(**kw) -> dict:  # noqa: ANN003
    base = dict(YEAR=2019, AGE=60, CATSCAN=1, ARRTIME="1030", VDAYR=2, IMMEDR=2, INJURY=0, CTHEAD=0, CTCHEST=0,
                CTAB=0, CTCONTRAST=2, ARREMS=1, DIAG1="R51-", PATWT=1000.0)
    base.update(kw)
    return base


def test_nhamcs_derivation_classifies_by_what_was_scanned_and_weights_visits():
    rows = [
        _row(CTHEAD=1, DIAG1="I639", PATWT=1000.0),                     # stroke pathway, stroke diagnosis
        _row(CTHEAD=1, DIAG1="R42-", PATWT=3000.0),                     # stroke pathway, mimic
        _row(INJURY=1, CTHEAD=1, CTAB=1, CTCONTRAST=1, ARRTIME="2315"),  # trauma wins over regions
        _row(CTAB=1, CTCONTRAST=1, VDAYR=1),                            # acute abdomen, Sunday
        _row(CTCHEST=1, CTCONTRAST=1, DIAG1="I269"),                    # PE pathway, PE diagnosis
        _row(CTCHEST=1, CTCONTRAST=2),                                  # non-contrast chest: other
        _row(IMMEDR=3, CTHEAD=1),                                       # not high acuity: ED-CT only
        _row(IMMEDR=-9, CTHEAD=1),                                      # triage missing: ED-CT only
        _row(AGE=12, CTHEAD=1),                                         # child: excluded
        _row(CATSCAN=0),                                                # no CT: counts toward ED visits only
        _row(ARRTIME="-9", CTHEAD=1),                                   # arrival time missing: not in hourly
    ]
    p = N.derive_profile(_records(rows), years=[2019], files=[], min_records=1, smoothing=None)
    em = p["emergency"]
    assert em["n_records"] == 7  # adult, CT, triage immediate/emergent: rows 0-5 and the missing-arrival row
    assert em["type_n"] == {"stroke": 3, "trauma": 1, "pulmonary_embolism": 1, "acute_abdomen": 1}
    assert em["other_n"] == 1
    w = {"stroke": 1000 + 3000 + 1000, "trauma": 1000, "pulmonary_embolism": 1000, "acute_abdomen": 1000}
    total = sum(w.values())
    for k, v in w.items():
        assert em["type_mix"][k] == pytest.approx(v / total, abs=1e-6)
    assert em["diagnosis_confirmed_share"]["stroke"] == pytest.approx(1000 / 5000, abs=1e-6)
    assert em["diagnosis_confirmed_share"]["pulmonary_embolism"] == pytest.approx(1.0)
    assert sum(em["hourly_n"]) == 6 and em["hourly_n"][10] == 5 and em["hourly_n"][23] == 1
    assert em["weekday_n"][6] == 1 and em["weekday_n"][0] == 6  # Sunday is last; Monday (VDAYR=2) first
    assert np.mean(em["hourly_intensity"]) == pytest.approx(1.0) and np.mean(em["weekday_factor"]) == pytest.approx(1.0)
    # adult CT visits (rows 0-7 and 10) out of adult ED visits (all but the child)
    assert p["ed_ct"]["n_records"] == 9
    assert p["ed_ct"]["share_of_adult_ed_visits"] == pytest.approx(11_000 / 12_000, abs=1e-4)  # shares are rounded to 4 dp


def test_committed_nhamcs_profile_is_valid_reliable_and_traceable():
    p = E.load_profile("nhamcs_ed_ct")
    assert E.validate_profile(p) == []
    assert p["source"]["years"] == [2016, 2017, 2018, 2019]
    assert all(len(f["sha256"]) == 64 for f in p["source"]["files"])
    em = p["emergency"]
    min_n = p["reliability"]["min_records_per_cell"]
    assert min_n >= 30  # NCHS: estimates from fewer than 30 sample records are unreliable
    assert min(em["type_n"].values()) >= min_n
    # every under-sampled hour is disclosed, and the simulated operating day (07:00-20:00) has none
    thin = [h for h, n in enumerate(em["hourly_n"]) if n < min_n]
    assert all(any(f.startswith(f"emergency hour {h:02d}") for f in p["reliability"]["flagged"]) for h in thin)
    assert not [h for h in thin if 7 <= h < 20]
    assert set(em["age_bands"]) == set(AGE_BANDS)


def test_emergency_arrivals_types_and_ages_follow_the_profile():
    prof = E.emergency_profile()
    assert prof is not None and prof.source_id.startswith("nhamcs")
    window = (8 * 60 + 40, 19 * 60)
    ems = [e for s in range(20) for e in generate_emergencies(200, 1_000 + s, window=window)]
    hours = np.array([int(e.door_at // 60) for e in ems])
    assert hours.min() >= 8 and hours.max() <= 18 and all(window[0] <= e.door_at <= window[1] for e in ems)
    lo, hi = window
    expected = np.array([prof.hourly[h] * (min(hi, 60 * (h + 1)) - max(lo, 60 * h)) for h in range(8, 19)])
    expected /= expected.sum()
    observed = np.bincount(hours - 8, minlength=11) / len(ems)
    assert 0.5 * np.abs(observed - expected).sum() < 0.03
    types = list(prof.type_mix)
    observed_mix = np.array([sum(e.emergency_type == t for e in ems) for t in types]) / len(ems)
    assert 0.5 * np.abs(observed_mix - np.array([prof.type_mix[t] for t in types])).sum() < 0.03
    ages = np.array([sum(e.patient.age_band == a for e in ems) for a in AGE_BANDS]) / len(ems)
    assert 0.5 * np.abs(ages - np.array([prof.age_bands[a] for a in AGE_BANDS])).sum() < 0.03


def test_builtin_profile_reproduces_the_previous_generator_exactly():
    ems = generate_emergencies(5, 3, profile=None)
    assert [(round(e.door_at, 3), e.emergency_type, e.patient.age_band, e.patient.pseudo_id) for e in ems] == [
        (758.694, "stroke", "80+", "PX-HJWX"), (781.611, "stroke", "18-29", "PX-RABY"),
        (891.886, "trauma", "18-29", "PX-U4RN"), (1080.747, "stroke", "60-69", "PX-7DDJ"),
        (1125.357, "stroke", "60-69", "PX-373A")]


def test_builtin_setting_switches_the_profile_off(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("SMARTCT_SYNTHETIC_PROFILE", "builtin")
    get_settings.cache_clear()
    try:
        assert E.emergency_profile() is None
    finally:
        monkeypatch.delenv("SMARTCT_SYNTHETIC_PROFILE")
        get_settings.cache_clear()
    assert E.emergency_profile() is not None


def test_forecast_history_has_the_profile_shape():
    prof = E.emergency_profile()
    hist = FC.synthetic_history(days=56 * 4)
    by_hour = hist.reshape(-1, 24).mean(axis=0)
    assert np.corrcoef(by_hour, prof.hourly)[0, 1] > 0.9
    by_weekday = hist.reshape(-1, 7, 24).sum(axis=2).mean(axis=0)
    assert np.corrcoef(by_weekday, prof.weekday)[0, 1] > 0.6
    old = FC.synthetic_history(days=56 * 4, profile=None).reshape(-1, 24).mean(axis=0)
    assert np.corrcoef(old, FC.HOURLY_PROFILE)[0, 1] > 0.9


def test_validator_rejects_malformed_profiles():
    p = E.load_profile("nhamcs_ed_ct")
    bad = {**p, "emergency": {**p["emergency"], "hourly_intensity": [1.0] * 23}}
    assert any("hourly_intensity" in e for e in E.validate_profile(bad))
    bad = {**p, "emergency": {**p["emergency"], "type_mix": {"stroke": 0.5, "alien": 0.5}}}
    assert any("type_mix" in e for e in E.validate_profile(bad))
