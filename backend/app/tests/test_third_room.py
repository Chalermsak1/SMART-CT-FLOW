"""A department with a third CT room: added as data, planned, scanned in, routed to, shown, and removable if unused."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import CTMachine, ExaminationOrder, SchedulePlan
from app.tests.conftest import seed

ROOM = {"id": "CT-3", "name": "CT-3 Complex (64-slice)", "lane": "complex", "ae_title": "CT3"}


def _add(api, **kw) -> dict:
    r = api("admin", "POST", "machines", json={**ROOM, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _drop(api, db) -> None:
    """Leave the shared test database with the two reference rooms only: discard the day (a new day would be booked
    into CT-3 too), remove the now unused room, then book a fresh day on CT-1 and CT-2."""
    from app.database.session import SessionLocal
    from app.simulation.scenarios import wipe_operational

    with SessionLocal() as s:
        wipe_operational(s)
        s.commit()
    r = api("admin", "DELETE", "machines/CT-3")
    assert r.status_code == 204, r.text
    seed()
    db.expire_all()
    assert db.get(CTMachine, "CT-3") is None


def _approve(api, reason: str) -> dict:
    act = api("radtech", "GET", "scheduler/plans/active").json()
    p = api("radtech", "POST", "scheduler/optimize", json={"reason": reason})
    assert p.status_code == 201, p.text
    r = api("radtech", "POST", f"scheduler/plans/{p.json()['id']}/approve",
            json={"expected_active_version": act["version"]})
    assert r.status_code == 200, r.text
    return p.json()


def test_only_department_managers_add_rooms_and_input_is_checked(day, api):
    assert api("radtech", "POST", "machines", json=ROOM).status_code == 403
    assert api("admin", "POST", "machines", json={**ROOM, "id": "CT-1"}).status_code == 409  # exists
    assert api("admin", "POST", "machines", json={**ROOM, "ae_title": "CT1"}).status_code == 409  # AE title in use
    assert api("admin", "POST", "machines", json={**ROOM, "lane": "mri"}).status_code == 422
    assert api("admin", "POST", "machines", json={**ROOM, "id": "room 3"}).status_code == 422
    assert api("admin", "DELETE", "machines/CT-2").status_code == 409  # a reference room is never removed


def test_a_third_room_is_planned_scanned_in_routed_to_and_reported(day, api, db):
    m = _add(api)
    try:
        assert m["lane"] == "complex" and m["status"] == "available" and m["ae_title"] == "CT3"
        ct2 = next(x for x in api("radtech", "GET", "machines").json() if x["id"] == "CT-2")
        assert {c["protocol"]: c["supported"] for c in m["capabilities"]} == \
            {c["protocol"]: c["supported"] for c in ct2["capabilities"]}  # a complex room like the reference one
        assert len(api("radtech", "GET", "machines").json()) == 3

        # predictions: the baseline knows the room (its lane's reference room stands in for a trained model)
        p = api("analyst", "POST", "ai/predict/duration",
                json={"protocol": "abdomen", "contrast": True, "machine_id": "CT-3"})
        assert p.status_code == 200 and p.json()["p50"] > 0
        ex = db.scalars(select(ExaminationOrder).where(ExaminationOrder.status == "scheduled")).first()
        by = api("analyst", "POST", "ai/predict/duration", json={"exam_id": ex.id}).json()["by_machine"]
        assert set(by) == {"CT-1", "CT-2", "CT-3"}

        # the planner uses it once a plan that includes it is approved, and it is in-lane for complex patients
        plan = _approve(api, "third room opened")
        snap = api("radtech", "GET", "queue/snapshot").json()
        assert {x["id"] for x in snap["machines"]} == {"CT-1", "CT-2", "CT-3"}
        assert len(snap["queue"]["CT-3"]) >= 5
        # a second complex room is in-lane for complex patients: the planner counts only true lane changes
        rooms = {x["id"]: x["lane"] for x in api("radtech", "GET", "machines").json()}
        sp = db.get(SchedulePlan, plan["id"])
        lanes = {e.id: e.preferred_lane for e in db.scalars(select(ExaminationOrder)).all()}
        placed = [a for a in sp.assignments if not a.locked]  # locked: patients already scanned (history)
        off = sum(1 for a in placed if rooms[a.machine_id] != lanes[a.exam_id])
        in_ct3 = [a for a in placed if a.machine_id == "CT-3" and lanes[a.exam_id] == "complex"]
        assert plan["metrics"]["non_preferred_lane"] == off and len(in_ct3) >= 5

        # the simulation scans patients in it, and the KPIs count it
        assert api("admin", "POST", "simulation/advance", json={"minutes": 90}).status_code == 200
        db.expire_all()
        done = db.scalars(select(ExaminationOrder).where(ExaminationOrder.assigned_machine_id == "CT-3",
                                                         ExaminationOrder.room_in_at.is_not(None))).all()
        assert len(done) >= 3
        k = api("radtech", "GET", "queue/snapshot").json()["kpis"]
        assert k["utilization"]["CT-3"] > 0

        # emergency routing considers it
        w = api("er.staff", "POST", "emergencies/what-if", json={"emergency_type": "trauma"}).json()
        assert "CT-3" in {o["machine_id"] for o in w["options"]}

        # Shadow Mode replays the live state with the three rooms
        r = api("radiologist", "POST", "shadow/run", json={"mode": "live_snapshot"})
        assert r.status_code == 201, r.text
        res = r.json()
        assert res["shadow_metrics"]["unserved"] == 0 and res["operational_metrics"]["unserved"] == 0

        # history refers to it now: it can be taken out of service, not deleted
        d = api("admin", "DELETE", "machines/CT-3")
        assert d.status_code == 409 and "out of service" in d.json()["error"]["message"]
    finally:
        _drop(api, db)


def _forget_rooms() -> None:
    """What another API process knows (or this one after a restart): only the two reference rooms."""
    from app.ai import duration as Dm
    from app.core import catalog as C

    Dm.ROOM_REFERENCE.clear()
    for model in (Dm.registry.baseline, getattr(Dm.registry.active, "baseline", None)):
        if model is not None:
            model.specs = C.default_machine_specs()


def test_a_process_that_did_not_add_the_room_still_predicts_it(day, api, db):
    from app.ai.duration import reference_room
    from app.main import init_database
    from app.services.predictions import refresh_estimates

    _add(api)
    try:
        # the duration endpoint, in a process that has not seen CT-3 yet
        _forget_rooms()
        p = api("analyst", "POST", "ai/predict/duration",
                json={"protocol": "abdomen", "contrast": True, "machine_id": "CT-3"})
        assert p.status_code == 200, p.text
        # an estimate for a patient sent to CT-3 (patient edits, transfers and emergencies refresh estimates)
        _forget_rooms()
        ex = db.scalars(select(ExaminationOrder).where(ExaminationOrder.status == "scheduled")).first()
        ex.assigned_machine_id = "CT-3"
        assert refresh_estimates(ex, ex.patient).p50 > 0
        db.rollback()
        # a restart loads the rooms before the first request
        _forget_rooms()
        init_database()
        assert reference_room("CT-3") == "CT-2"
    finally:
        _drop(api, db)


def test_an_unused_added_room_can_be_removed(day, api, db):
    _add(api, lane="fast_track", name="CT-3 Fast-Track", ae_title="CT3")
    r = api("admin", "DELETE", "machines/CT-3")
    assert r.status_code == 204
    db.expire_all()
    assert db.get(CTMachine, "CT-3") is None
    rows = api("admin", "GET", "audit?action=machine.").json()["items"]
    assert {"machine.add", "machine.remove"} <= {x["action"] for x in rows}


@pytest.fixture(autouse=True)
def _never_leave_a_third_room(engine):
    yield
    from app.database.session import SessionLocal

    with SessionLocal() as s:
        assert s.get(CTMachine, "CT-3") is None, "a test left CT-3 behind"
