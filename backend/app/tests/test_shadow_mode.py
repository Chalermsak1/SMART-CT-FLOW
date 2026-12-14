"""Shadow Mode must never change operational data."""

from __future__ import annotations

import hashlib
import json

import pytest
from sqlalchemy import text

from app.database.session import SessionLocal
from app.models import ShadowResult
from app.services.shadow import ShadowIsolationError, guard_readonly

TABLES = ["schedule_plans", "schedule_assignments", "schedule_heads", "queue_entries", "examination_orders",
          "scan_sessions", "emergency_cases", "transfer_cases", "ct_machines", "preparation_tasks", "sim_state"]


def fingerprint() -> str:
    h = hashlib.sha256()
    with SessionLocal() as s:
        for t in TABLES:
            rows = s.execute(text(f"SELECT * FROM {t} ORDER BY 1")).all()
            h.update(json.dumps([list(map(str, r)) for r in rows]).encode())
    return h.hexdigest()


@pytest.mark.parametrize("payload", [{"mode": "live_snapshot", "strategy": "balanced"},
                                     {"mode": "live_snapshot", "strategy": "batching"},
                                     {"mode": "day_replay"}])
def test_shadow_runs_do_not_modify_operations(day, api, payload):
    before = fingerprint()
    r = api("analyst", "POST", "shadow/run", json=payload)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["committed"] is False and body["comparison"]
    assert fingerprint() == before


def test_guard_blocks_writes():
    with SessionLocal() as s:
        guard_readonly(s)
        s.execute(text("SELECT 1"))
        from app.models import CTMachine

        m = s.get(CTMachine, "CT-1")
        m.status = "down"
        with pytest.raises(ShadowIsolationError):
            s.flush()
        s.rollback()


def test_shadow_results_cannot_be_marked_committed(day, db):
    db.add(ShadowResult(mode="live_snapshot", strategy="x", service_day=day and __import__("datetime").date.today(),
                        config={}, operational_metrics={}, shadow_metrics={}, comparison={}, alternative_schedule=[],
                        events_replayed=0, solver={}, committed=True))
    with pytest.raises(Exception):
        db.flush()
    db.rollback()


def test_shadow_report(day, api):
    api("analyst", "POST", "shadow/run", json={"mode": "day_replay"})
    rep = api("analyst", "GET", "shadow/report").json()
    assert rep["runs"] >= 1 and rep["committed_any"] is False
    m = rep["metrics"]["avg_wait_min"]
    assert m["mean_shadow"] < m["mean_operational"]  # AI flow beats the traditional replay on the same cohort
