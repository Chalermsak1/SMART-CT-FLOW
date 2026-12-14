"""Configurable volumes: nothing is hard-coded to 95 patients."""

from __future__ import annotations

import pytest

from app.tests.conftest import seed


@pytest.mark.parametrize("n", [95, 120, 200])
def test_seeded_day_scales(engine, api, n):
    info = seed("normal", n=n, start=480)
    assert info["patients"] == n
    plan = api("radtech", "GET", "scheduler/plans/active").json()
    routine = [a for a in plan["assignments"] if not a["is_emergency"]]
    assert len(routine) == n
    v = api("radtech", "GET", f"scheduler/plans/{plan['id']}/validate").json()
    assert v["valid"] and v["unique_exams"], v["machine_conflicts"][:3]
    per = {m: sum(1 for a in routine if a["machine_id"] == m) for m in ("CT-1", "CT-2")}
    assert min(per.values()) >= 0.3 * n, per
    snap = api("radtech", "GET", "queue/snapshot").json()
    assert snap["kpis"]["total_scheduled"] == n
    sim = api("analyst", "POST", "analytics/simulate", json={"n_patients": n}).json()
    assert sim["smart"]["metrics"]["avg_wait_min"] < sim["traditional"]["metrics"]["avg_wait_min"]
