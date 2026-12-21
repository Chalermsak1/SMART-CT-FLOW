"""A-01 (H-01, H-13): an emergency routing that waits too long for approval is escalated: the alert repeats at the
department's set time and asks a second authorised person to decide. Escalation never decides anything itself."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import AuditLog, EmergencyCase, Notification, OperationalEvent
from app.tests.conftest import seed

KIND = "emergency.approval_overdue"


@pytest.fixture()
def quiet_day(engine):
    return seed("normal", start=600)


def _advance(api, minutes):
    r = api("admin", "POST", "simulation/advance", json={"minutes": minutes})
    assert r.status_code == 200 and r.json()["engine_error"] is None, r.text


def _create(api):
    r = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke"})
    assert r.status_code == 201, r.text
    return r.json()


def _overdue(db, case_id: int) -> list[Notification]:
    db.expire_all()
    rows = db.scalars(select(Notification).where(Notification.kind == KIND).order_by(Notification.id)).all()
    return [n for n in rows if (n.payload or {}).get("case_id") == case_id]


def _logged(db, case_id: int) -> int:
    db.expire_all()
    rows = db.scalars(select(OperationalEvent).where(OperationalEvent.kind == KIND)).all()
    return sum(1 for ev in rows if (ev.payload or {}).get("case_id") == case_id)


def _settings(api, **changes):
    r = api("admin", "PUT", "department/settings", json=changes)
    assert r.status_code == 200, r.text
    return r.json()


def test_an_unapproved_routing_escalates_at_the_set_time_and_each_multiple_without_deciding_it(quiet_day, api, db):
    case = _create(api)
    _advance(api, 2.5)
    assert _overdue(db, case["id"]) == []
    _advance(api, 1)  # 3.5 min waiting: past the default of 3
    first = _overdue(db, case["id"])
    assert len(first) == 1 and first[0].severity == "critical" and first[0].audience == "staff"
    assert case["code"] in first[0].title and "radiologist or chief radiographer" in first[0].body
    _advance(api, 1)
    assert len(_overdue(db, case["id"])) == 1 and _logged(db, case["id"]) == 1  # once per level
    _advance(api, 2)  # 6.5 min: the second level
    assert len(_overdue(db, case["id"])) == 2 and _logged(db, case["id"]) == 2
    db.expire_all()
    assert db.get(EmergencyCase, case["id"]).status == "proposed"  # nothing approved or changed by escalating


def test_escalation_stops_once_the_routing_is_approved(quiet_day, api, db):
    case = _create(api)
    _advance(api, 3.5)
    assert len(_overdue(db, case["id"])) == 1
    act = api("radtech", "GET", "scheduler/plans/active").json()
    case = api("radtech", "GET", f"emergencies/{case['id']}").json()
    r = api("radiologist", "POST", f"emergencies/{case['id']}/approve", json={"expected_active_version": act["version"]})
    assert r.status_code == 200, r.text
    _advance(api, 4)
    assert len(_overdue(db, case["id"])) == 1


def test_the_wait_restarts_after_a_rejection_but_not_after_a_re_preview(quiet_day, api, db):
    case = _create(api)
    _advance(api, 2)
    assert api("er.staff", "POST", f"emergencies/{case['id']}/preview", json={}).status_code == 200
    _advance(api, 1.5)  # 3.5 min since the first proposal: a re-preview does not restart the wait
    assert len(_overdue(db, case["id"])) == 1
    r = api("radiologist", "POST", f"emergencies/{case['id']}/reject", json={"reason": "check the other room"})
    assert r.status_code == 200, r.text
    assert api("er.staff", "POST", f"emergencies/{case['id']}/preview", json={}).status_code == 200
    _advance(api, 2.5)  # 2.5 min into the new wait
    assert len(_overdue(db, case["id"])) == 1
    _advance(api, 1)
    assert len(_overdue(db, case["id"])) == 2


def test_the_board_shows_when_the_wait_started(quiet_day, api, db):
    now = api("radtech", "GET", "queue/snapshot").json()["clock"]["minute"]
    case = _create(api)
    assert case["awaiting_since"] == pytest.approx(now, abs=0.01)
    snap = api("radtech", "GET", "queue/snapshot").json()
    row = next(e for e in snap["emergencies"] if e["id"] == case["id"])
    assert row["awaiting_since"] == pytest.approx(now, abs=0.01)
    act = api("radtech", "GET", "scheduler/plans/active").json()
    api("radiologist", "POST", f"emergencies/{case['id']}/approve", json={"expected_active_version": act["version"]})
    assert api("radtech", "GET", f"emergencies/{case['id']}").json()["awaiting_since"] is None


def test_the_department_sets_the_escalation_time_within_limits_and_it_is_audited(quiet_day, api, db):
    assert api("admin", "GET", "department/settings").json()["approval_escalate_min"] == 3
    for bad in (0, 31):
        assert api("admin", "PUT", "department/settings", json={"approval_escalate_min": bad}).status_code == 422
    assert api("nurse", "PUT", "department/settings", json={"approval_escalate_min": 5}).status_code == 403
    try:
        assert _settings(api, approval_escalate_min=5)["approval_escalate_min"] == 5
        db.expire_all()
        row = db.scalars(select(AuditLog).where(AuditLog.action == "department.settings").order_by(AuditLog.id.desc())).first()
        assert row.detail["before"]["approval_escalate_min"] == 3 and row.detail["after"]["approval_escalate_min"] == 5
        case = _create(api)
        _advance(api, 4)
        assert _overdue(db, case["id"]) == []
        _advance(api, 1.5)
        assert len(_overdue(db, case["id"])) == 1
    finally:
        _settings(api, approval_escalate_min=3)  # settings persist across tests in the session database
