"""Synthetic scenarios run through the live engine (DB-backed simulation)."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models import EmergencyCase, ExaminationOrder, ScanSession
from app.tests.conftest import seed


def _advance(api, minutes):
    r = api("admin", "POST", "simulation/advance", json={"minutes": minutes})
    assert r.status_code == 200 and r.json()["engine_error"] is None
    return r.json()


def test_engine_progresses_and_never_double_books(day, api, db):
    done0 = db.scalar(select(func.count()).select_from(ScanSession).where(ScanSession.status == "completed"))
    for _ in range(4):
        _advance(api, 15)
        db.expire_all()
        active = db.execute(select(ScanSession.machine_id, func.count()).where(ScanSession.status == "active")
                            .group_by(ScanSession.machine_id)).all()
        assert all(c == 1 for _, c in active)
    done1 = db.scalar(select(func.count()).select_from(ScanSession).where(ScanSession.status == "completed"))
    assert done1 > done0 + 4
    snap = api("radtech", "GET", "queue/snapshot").json()
    assert snap["kpis"]["completed"] >= done1 - 2 and set(snap["queue"]) == {"CT-1", "CT-2"}


@pytest.mark.parametrize("scenario,case", [("emergency_case1", "case1"), ("emergency_case2", "case2")])
def test_case_scenarios_produce_expected_case(engine, api, db, scenario, case):
    seed(scenario, start=600)
    _advance(api, 1)
    for _ in range(12):
        db.expire_all()
        live = db.scalars(select(EmergencyCase).where(EmergencyCase.status == "proposed")).all()
        if live:
            break
        _advance(api, 5)
    assert live, "scripted emergency did not arrive"
    assert live[0].case_type == case, live[0].analysis["rationale"]
    assert live[0].analysis["agrees_with_analysis"]


def test_scenario_reset_is_reproducible_whatever_ran_before(engine, api, db):
    """A reset scenario is a pure function of (scenario, seed, size, start): learning state left by earlier
    activity in the process (duration calibration, recalibration counter) must not change the seeded day, and nor
    may database ids, which PostgreSQL never reuses (the day is compared by its own accession numbers)."""
    def seeded_day():
        db.expire_all()
        return db.execute(select(ExaminationOrder.accession, ScanSession.machine_id, ScanSession.status, ScanSession.room_in_at)
                          .join(ExaminationOrder, ExaminationOrder.id == ScanSession.exam_id)
                          .order_by(ExaminationOrder.accession)).all()

    seed("emergency_case2", start=600)
    _advance(api, 30)  # the scripted stroke arrives at 10:00:30; its synthetic room time and readiness play out
    first = seeded_day()
    seed("multi_emergency", start=600)
    _advance(api, 45)  # completions → the engine refits calibration from this other day
    seed("emergency_case2", start=600)
    _advance(api, 30)
    assert seeded_day() == first


def test_multi_emergency_each_requires_approval(engine, api, db):
    seed("multi_emergency", start=600)
    _advance(api, 8)
    db.expire_all()
    cases = db.scalars(select(EmergencyCase).where(EmergencyCase.status.in_(("proposed", "approved")))).all()
    live = [c for c in cases if c.door_at is not None and c.status == "proposed"]
    assert len(live) >= 2  # nothing is auto-committed for live emergencies
    act = api("radtech", "GET", "scheduler/plans/active").json()
    latest = max(live, key=lambda c: c.id)
    r = api("radtech", "POST", f"emergencies/{latest.id}/approve", json={"expected_active_version": act["version"]})
    assert r.status_code == 200, r.text
    _advance(api, 30)
    db.expire_all()
    e = db.get(ExaminationOrder, latest.exam_id)
    assert e.status in ("in_room", "scanning", "turnover", "completed")


def test_machine_downtime_scenario(engine, api, db):
    seed("machine_downtime", start=600)
    _advance(api, 3)
    m = api("radtech", "GET", "machines/CT-1").json()
    assert m["status"] == "down"
    pending = api("radtech", "GET", "scheduler/plans?status=proposed").json()["items"]
    assert any(p["kind"] == "downtime" for p in pending)
    _advance(api, 10)
    db.expire_all()
    n = db.scalar(select(func.count()).select_from(ScanSession).where(
        ScanSession.machine_id == "CT-1", ScanSession.status == "active",
        ScanSession.room_in_at > __import__("app.services.clock", fromlist=["x"]).sim_now(db).at(603)))
    assert n == 0  # no new patient enters a down room


def test_delayed_transfer_scenario_updates_eta(engine, api, db):
    seed("delayed_transfer", start=600)
    _advance(api, 1)
    trs = api("coordinator.b", "GET", "transfers?status=accepted,departed").json()["items"]
    scripted = max(trs, key=lambda t: t["id"])
    eta_before = scripted["eta"]
    _advance(api, 40)
    after = api("coordinator.b", "GET", f"transfers/{scripted['id']}").json()
    assert after["eta"] is None or after["status"] != "departed" or after["eta"] > eta_before
    kinds = {n["kind"] for n in api("coordinator.b", "GET", "notifications?limit=200").json()["items"]}
    assert "transfer.eta_changed" in kinds


def test_clock_stops_and_reports_end_of_simulated_day(day):
    """At 23:59 the live clock stops (running=False) and says so, instead of claiming to run while frozen."""
    from sqlalchemy import select

    from app.database.session import SessionLocal
    from app.models import OperationalEvent, SimState
    from app.simulation.engine import DAY_END_MIN, engine as sim_engine

    with SessionLocal() as db:
        st = db.get(SimState, 1)
        st.sim_minute, st.running, st.speed = DAY_END_MIN - 0.5, True, 60.0
        st.lease_owner = None
        db.commit()
    sim_engine.tick(5.0)  # 5 real seconds at 60x = 5 simulated minutes, more than is left in the day
    with SessionLocal() as db:
        st = db.get(SimState, 1)
        assert st.running is False and st.sim_minute == DAY_END_MIN
        kinds = db.scalars(select(OperationalEvent.kind).where(OperationalEvent.kind == "simulation.day_ended")).all()
        assert kinds == ["simulation.day_ended"]
