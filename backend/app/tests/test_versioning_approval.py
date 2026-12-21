"""Immutable schedule versions, human approval, optimistic concurrency, rollback, idempotency."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import ExaminationOrder, Notification, ScheduleAssignment, SchedulePlan
from app.models.schedule import ImmutableScheduleError


def _active(api):
    r = api("radtech", "GET", "scheduler/plans/active")
    assert r.status_code == 200
    return r.json()


def test_optimizer_only_proposes_until_approved(day, api):
    before = _active(api)
    r = api("radtech", "POST", "scheduler/optimize", json={"reason": "test re-optimisation"})
    assert r.status_code == 201, r.text
    plan = r.json()
    assert plan["status"] == "proposed" and plan["based_on_version"] == before["version"]
    assert _active(api)["version"] == before["version"]  # nothing committed without approval
    v = api("radtech", "GET", f"scheduler/plans/{plan['id']}/validate").json()
    assert v["valid"] and v["unique_exams"], v


def test_approve_requires_permission_and_current_version(day, api):
    act = _active(api)
    plan = api("radtech", "POST", "scheduler/optimize", json={"reason": "approval test"}).json()
    assert api("analyst", "POST", f"scheduler/plans/{plan['id']}/approve",
               json={"expected_active_version": act["version"]}).status_code == 403
    assert api("er.staff", "POST", f"scheduler/plans/{plan['id']}/approve",
               json={"expected_active_version": act["version"]}).status_code == 403
    stale = api("radtech", "POST", f"scheduler/plans/{plan['id']}/approve",
                json={"expected_active_version": act["version"] - 1})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_schedule_version"
    ok = api("radiologist", "POST", f"scheduler/plans/{plan['id']}/approve",
             json={"expected_active_version": act["version"], "comment": "approved in test"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "active"
    new = _active(api)
    assert new["version"] == plan["version"]
    old = api("radtech", "GET", f"scheduler/plans/{act['id']}").json()
    assert old["status"] == "superseded"


def test_concurrent_proposals_second_approval_is_stale(day, api):
    act = _active(api)
    p1 = api("radtech", "POST", "scheduler/optimize", json={"reason": "concurrent A"}).json()
    p2 = api("radtech", "POST", "scheduler/optimize", json={"reason": "concurrent B"}).json()
    assert api("radtech", "POST", f"scheduler/plans/{p1['id']}/approve",
               json={"expected_active_version": act["version"]}).status_code == 200
    r = api("radtech", "POST", f"scheduler/plans/{p2['id']}/approve", json={"expected_active_version": act["version"]})
    assert r.status_code == 409
    assert api("radtech", "GET", f"scheduler/plans/{p2['id']}").json()["status"] in ("expired", "proposed")


def test_reject_and_idempotent_approval(day, api):
    act = _active(api)
    p = api("radtech", "POST", "scheduler/optimize", json={"reason": "to reject"}).json()
    r = api("radtech", "POST", f"scheduler/plans/{p['id']}/reject", json={"reason": "not clinically needed"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert api("radtech", "POST", f"scheduler/plans/{p['id']}/approve",
               json={"expected_active_version": act["version"]}).status_code == 409
    p2 = api("radtech", "POST", "scheduler/optimize", json={"reason": "idempotency"}).json()
    body = {"expected_active_version": act["version"]}
    h = {"Idempotency-Key": "test-idem-approve-1"}
    a = api("radtech", "POST", f"scheduler/plans/{p2['id']}/approve", json=body, headers=h)
    b = api("radtech", "POST", f"scheduler/plans/{p2['id']}/approve", json=body, headers=h)
    assert a.status_code == b.status_code == 200
    assert b.json().get("idempotent_replay") is True and b.json()["version"] == a.json()["version"]
    c = api("radtech", "POST", f"scheduler/plans/{p2['id']}/approve", json={"expected_active_version": 99}, headers=h)
    assert c.status_code == 409  # same key, different body


def test_rollback_creates_new_version(day, api):
    act = _active(api)
    p = api("radtech", "POST", "scheduler/optimize", json={"reason": "will be rolled back"}).json()
    api("radtech", "POST", f"scheduler/plans/{p['id']}/approve", json={"expected_active_version": act["version"]})
    cur = _active(api)
    r = api("radtech", "POST", f"scheduler/plans/{act['id']}/rollback",
            json={"expected_active_version": cur["version"], "reason": "revert test"})
    assert r.status_code == 200, r.text
    rb = r.json()
    assert rb["kind"] == "rollback" and rb["version"] == cur["version"] + 1 and rb["status"] == "active"
    assert api("radtech", "GET", f"scheduler/plans/{rb['id']}/validate").json()["valid"]


def test_assignments_and_plan_content_are_immutable(day, db):
    a = db.scalars(select(ScheduleAssignment).limit(1)).first()
    a.machine_id = "CT-2" if a.machine_id == "CT-1" else "CT-1"
    with pytest.raises(ImmutableScheduleError):
        db.flush()
    db.rollback()
    plan = db.scalars(select(SchedulePlan).where(SchedulePlan.status == "superseded")).first()
    plan.reason = "tampered"
    with pytest.raises(ImmutableScheduleError):
        db.flush()
    db.rollback()
    plan = db.scalars(select(SchedulePlan).where(SchedulePlan.status == "superseded")).first()
    plan.status = "active"  # superseded versions can never be re-activated in place
    with pytest.raises(ImmutableScheduleError):
        db.flush()
    db.rollback()
    with pytest.raises(ImmutableScheduleError):
        db.delete(db.scalars(select(SchedulePlan).limit(1)).first())
        db.flush()


def test_booked_patients_moved_ten_minutes_or_more_are_told(day, api, db):
    """Hazard H-06: approving a re-plan must not move a booked patient's appointment without telling them."""
    act = _active(api)["version"]
    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke"})
    assert case.status_code == 201, case.text
    case = case.json()
    ok = api("radiologist", "POST", f"emergencies/{case['id']}/approve", json={"expected_active_version": act})
    assert ok.status_code == 200, ok.text
    db.expire_all()
    version = case["proposed_plan"]["version"]
    told = {n.exam_id: n for n in db.scalars(select(Notification).where(Notification.kind == "appointment.changed")).all()
            if n.payload.get("version") == version}  # a notice from the last hour is updated in place, not duplicated
    rows = db.scalars(select(ScheduleAssignment).where(ScheduleAssignment.plan_id == case["proposed_plan"]["id"])).all()
    booked = {a.exam_id: a for a in rows if not a.locked and a.shift_min is not None
              and (ex := db.get(ExaminationOrder, a.exam_id)).category in ("OPD", "IPD") and not ex.is_emergency}
    moved = {i for i, a in booked.items() if abs(a.shift_min) >= 10}
    assert moved, "the emergency should displace booked patients in this scenario"
    assert moved <= set(told)
    for i in moved:
        assert ("later" in told[i].title) == (booked[i].shift_min > 0)
    assert not (set(booked) - moved) & set(told)  # small shifts are not announced


def test_pending_schedule_proposals_include_delay_summary_in_snapshot(day, api):
    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke"}).json()
    snap = api("radiologist", "GET", "queue/snapshot").json()
    row = next(p for p in snap["schedule"]["pending"] if p["id"] == case["proposed_plan"]["id"])
    assert "avg_delay_min" in row and "max_delay_min" in row and "delayed_count" in row
    assert row["avg_delay_min"] == case["proposed_plan"]["changes"]["avg_delay_min"]
    assert row["max_delay_min"] == case["proposed_plan"]["changes"]["max_delay_min"]
