"""The clinical build (SMARTCT_CLINICAL_MODE): no demo tools on the API, no published password, a clock that runs at
real speed and cannot be paused, jumped or reset by a user. Patient flow is still the synthetic day until Stage 2."""

from __future__ import annotations

import pytest

from app.core.config import DEFAULT_DEMO_PASSWORD, Settings, get_settings
from app.tests.conftest import seed

CONTROLS = [("POST", "simulation/start", None), ("POST", "simulation/pause", None),
            ("PUT", "simulation/speed", {"speed": 5}), ("POST", "simulation/advance", {"minutes": 10}),
            ("POST", "simulation/reset", {"scenario": "normal"})]


@pytest.fixture
def clinical(monkeypatch):
    monkeypatch.setattr(get_settings(), "clinical_mode", True)


def test_simulation_controls_refused_in_clinical_mode(api, engine, clinical):
    seed()
    for method, path, body in CONTROLS:
        r = api("admin", method, path, json=body)
        assert r.status_code == 409, (path, r.status_code, r.text)
        assert "clinical build" in r.json()["error"]["message"]
    assert api("admin", "GET", "simulation/state").status_code == 200  # reading the clock still works


def test_simulation_controls_still_work_outside_clinical_mode(api, engine):
    seed()
    assert api("admin", "POST", "simulation/pause").status_code == 200


def test_traffic_report_refused_in_clinical_mode(api, engine, clinical):
    seed()
    tr = api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": "brain",
                                                          "contrast": False, "urgency": "urgent"}).json()
    r = api("coordinator.b", "POST", f"transfers/{tr['id']}/traffic", json={"delay_min": 10})
    assert r.status_code == 409 and "clinical build" in r.json()["error"]["message"]


def test_clinical_mode_refuses_the_published_password_and_runs_the_clock_at_real_speed(monkeypatch):
    for var in ("SMARTCT_DEMO_PASSWORD", "SMARTCT_SIM_SPEED", "SMARTCT_SIM_AUTOSTART"):
        monkeypatch.delenv(var, raising=False)
    base = {"_env_file": None, "environment": "development", "clinical_mode": True, "jwt_secret": "c" * 40}
    with pytest.raises(ValueError, match="SMARTCT_DEMO_PASSWORD"):
        Settings(**base, demo_password=DEFAULT_DEMO_PASSWORD)
    s = Settings(**base, demo_password="set-by-the-site-123", sim_speed=10.0, sim_autostart=False)
    assert (s.sim_speed, s.sim_autostart) == (1.0, True)


def test_clinical_mode_is_announced_by_the_health_endpoint(client, engine, clinical):
    body = client.get("/health").json()
    assert body.get("clinical_mode") is True
