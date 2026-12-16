"""Tuning the duration baseline with a department's own past room times (CSV), checked on a later holdout."""

from __future__ import annotations

import pytest

from app.services import local_calibration as L
from app.services.predictions import registry


def _sample(api, rows: int = 400) -> str:
    r = api("analyst", "GET", "ai/calibration-import/sample", params={"rows": rows})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    return r.text


@pytest.fixture()
def no_import(engine, api):
    api("admin", "DELETE", "ai/calibration-import/active")
    yield
    api("admin", "DELETE", "ai/calibration-import/active")


def test_identifying_columns_are_refused_without_echoing_values(no_import, api):
    csv = "date,HN,patient_name,protocol,contrast,room_minutes\n2026-11-02,123456,Somchai X,brain,no,9\n"
    r = api("analyst", "POST", "ai/calibration-import/preview", json={"csv": csv})
    assert r.status_code == 422
    msg = r.json()["error"]["message"]
    assert "hn" in msg and "patient_name" in msg and "123456" not in r.text and "Somchai" not in r.text


def test_preview_recovers_a_departments_own_durations_on_a_later_holdout(no_import, api):
    csv = _sample(api)
    bad = ("2026-12-01,08:00,ct spine,no,12,,,\n"        # unknown protocol
           "2026-12-01,08:10,brain,no,600,,,\n"          # implausible room time
           "31/02/2026,08:20,brain,no,9,,,\n")           # not a date
    r = api("radtech", "POST", "ai/calibration-import/preview", json={"csv": csv + bad})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["rows"]["used"] == 400 and rep["rows"]["skipped"] == {"protocol": 1, "room_minutes": 1, "date": 1}
    assert rep["split"]["fit"] == 280 and rep["split"]["holdout"] == 120
    assert rep["split"]["fit_until"] <= rep["split"]["holdout_from"]  # later data checks the fit
    f = rep["factors"]
    # The synthetic example was generated with abdomen 15% longer and brain 10% shorter than the model's prior.
    assert f["abdomen"] > 1.08 and f["brain"] < 0.95
    cur, new = rep["holdout"]["current"], rep["holdout"]["imported"]
    assert new["mae_min"] < cur["mae_min"]
    assert abs(new["p90_coverage"] - 0.9) <= rep["p90_tolerance"]  # within sampling error of 90% on 120 rows
    assert rep["better_on_holdout"] and rep["applied"] is False


def test_apply_tunes_the_baseline_and_live_learning_refines_it(no_import, api, db):
    csv = _sample(api)
    before = api("admin", "POST", "ai/models/recalibrate").json()["calibration"]  # live calibration of this day
    assert api("radtech", "POST", "ai/calibration-import/apply", json={"csv": csv}).status_code == 403
    r = api("analyst", "POST", "ai/calibration-import/apply", json={"csv": csv, "note": "RIS export Oct–Nov"})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["applied"] is True and out["version_id"]
    active = api("radtech", "GET", "ai/calibration-import").json()
    assert active["version_id"] == out["version_id"] and active["rows"] == 400 and active["note"] == "RIS export Oct–Nov"
    assert active["fit"] == 280 and active["holdout"] == 120 and active["holdout_check"]["imported"]["n"] == 120
    cal = registry.baseline.calibration
    assert cal["abdomen"] > before.get("abdomen", 1.0)  # the import is the prior the live sessions refine
    # Live recalibration keeps the import as its starting point instead of discarding it.
    api("admin", "POST", "ai/models/recalibrate")
    assert registry.baseline.calibration["abdomen"] > before.get("abdomen", 1.0)
    assert api("radtech", "DELETE", "ai/calibration-import/active").status_code == 403
    assert api("analyst", "DELETE", "ai/calibration-import/active").status_code == 200
    assert api("radtech", "GET", "ai/calibration-import").json() is None
    assert registry.baseline.calibration.get("abdomen", 1.0) == pytest.approx(before.get("abdomen", 1.0))


def test_parsing_thai_dates_contrast_words_and_too_few_rows():
    rows, skipped, ignored = L.parse(
        "Date,Time,Protocol,Contrast,Room minutes,Ward\n"
        "15/11/2569,09:05,CT Brain,without,8.5,OPD\n"     # Buddhist Era year
        "2026-11-15,09:20,CT Abdomen/Pelvis,+C,16,IPD\n"
        "2026-11-15,09:40,CTA,yes,21,\n")
    assert [r.x.protocol for r in rows] == ["brain", "abdomen", "cta"]
    assert [r.x.contrast for r in rows] == [False, True, True]
    assert rows[0].when.year == 2026 and not skipped and ignored == ["ward"]
    with pytest.raises(L.ImportRefused, match="at least 40"):
        L.preview("date,protocol,contrast,room_minutes\n2026-11-15,brain,no,9\n")
