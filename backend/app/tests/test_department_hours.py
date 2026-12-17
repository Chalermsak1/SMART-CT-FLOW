"""Department opening hours (settings) drive the planner's overtime, the utilisation KPI and the booking plan."""

from __future__ import annotations

from sqlalchemy import select

from app.models import ExaminationOrder, SchedulePlan
from app.scheduler.emergency import STAFF_CALL_IN_MIN
from app.services.clock import sim_now
from app.tests.conftest import seed


def _optimize(api, reason: str) -> dict:
    r = api("radtech", "POST", "scheduler/optimize", json={"reason": reason})
    assert r.status_code == 201, r.text
    return r.json()


def _hours(api, opening: float, closing: float) -> None:
    s = api("admin", "GET", "department/settings").json()
    r = api("admin", "PUT", "department/settings",
            json={"opening_min": opening, "closing_min": closing, "expected_version": s["row_version"]})
    assert r.status_code == 200, r.text


def test_opening_hours_drive_overtime_utilisation_and_the_booking(day, api, db):
    base = _optimize(api, "default hours")
    util = api("radtech", "GET", "queue/snapshot").json()["kpis"]["utilization"]
    try:
        _hours(api, 540, 900)  # 09:00–15:00
        short = _optimize(api, "closes at 15:00")
        # Work past 15:00 is now overtime for the planner (it was not before 20:00).
        assert short["metrics"]["overtime_min"] > base["metrics"]["overtime_min"] + 60
        k = api("radtech", "GET", "queue/snapshot").json()["kpis"]
        assert k["utilization"] != util  # measured from 09:00, not 08:00
        assert k["operating"] == {"opening": "09:00", "closing": "15:00"}

        seed(start=600.0, seed_=3)  # a new day is booked from the opening hour
        assert _first_booking(db) >= 540 - 1e-6
    finally:
        _hours(api, 480, 1200)
    seed(start=600.0, seed_=3)
    assert _first_booking(db) < 540  # default hours: booking from 08:00


def _booking_reason(db) -> str:
    db.expire_all()
    return db.scalars(select(SchedulePlan).where(SchedulePlan.kind == "baseline").order_by(SchedulePlan.id.desc())).first().reason


def test_a_day_that_does_not_fit_tells_the_approver_when_its_plan_ends(engine, db):
    # A busy list is booked at P50 x 1.15 and runs past the target rather than being crammed (which doubled waits):
    # the person approving the booking plan sees that it does not fit, and can move patients or extend the session.
    seed("high_volume", n=120, start=480.0, seed_=3)
    reason = _booking_reason(db)
    assert "P50 x 1.15" in reason and "does not fit by 19:30" in reason, reason
    seed()
    assert "does not fit" not in _booking_reason(db)


def _first_booking(db) -> float:
    """Earliest booked appointment of a scheduled (non-emergency) patient on today's synthetic day."""
    db.expire_all()
    now = sim_now(db)
    return min(now.minutes(e.appointment_at) for e in db.scalars(select(ExaminationOrder)).all()
               if not e.is_emergency and e.appointment_at is not None)


def _ct2_option(api) -> dict:
    r = api("er.staff", "POST", "emergencies/what-if", json={"emergency_type": "stroke"})
    assert r.status_code == 200, r.text
    return {**next(o for o in r.json()["options"] if o["machine_id"] == "CT-2")["analysis"], "now": r.json()["now"]}


def test_room_settings_feed_emergency_routing_and_are_versioned(day, api, db):
    m = api("radtech", "GET", "machines/CT-2").json()
    before = _ct2_option(api)
    assert before["staff_ready"] and before["transport_min"] == m["transport_from_ed_min"]
    body = {"staff_ready": False, "transport_from_ed_min": 6.0, "expected_row_version": m["row_version"]}
    assert api("er.staff", "PUT", "machines/CT-2/settings", json=body).status_code == 403
    assert api("radtech", "PUT", "machines/CT-2/settings",
               json={**body, "transport_from_ed_min": 99}).status_code == 422
    r = api("radtech", "PUT", "machines/CT-2/settings", json=body)
    assert r.status_code == 200, r.text
    try:
        out = r.json()
        assert out["staff_ready"] is False and out["transport_from_ed_min"] == 6.0
        assert out["row_version"] == m["row_version"] + 1
        assert api("radtech", "PUT", "machines/CT-2/settings", json=body).status_code == 409  # stale version
        after = _ct2_option(api)
        assert not after["staff_ready"] and after["transport_min"] == 6.0 + STAFF_CALL_IN_MIN  # walk + call-in
        # Staff called in and a longer walk: the patient cannot be in CT-2 before both, and CT-2 cannot get earlier.
        assert after["room_in_at"] >= after["now"] + 6.0 + STAFF_CALL_IN_MIN - 0.01
        assert after["door_to_ct_p50"] >= before["door_to_ct_p50"]
        audit = api("admin", "GET", "audit", params={"action": "machine.settings"}).json()
        rows = audit["items"] if isinstance(audit, dict) else audit
        assert any(a.get("entity_id") == "CT-2" for a in rows)
    finally:
        cur = api("radtech", "GET", "machines/CT-2").json()
        api("radtech", "PUT", "machines/CT-2/settings",
            json={"staff_ready": m["staff_ready"], "transport_from_ed_min": m["transport_from_ed_min"],
                  "expected_row_version": cur["row_version"]})
