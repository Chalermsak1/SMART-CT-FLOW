"""Pre-arrival alerts, the CT-readiness checklist, stand-down and the department's emergency targets."""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import select

from app.core import catalog as C
from app.models import (
    EmergencyCase,
    ExaminationOrder,
    Notification,
    PreparationTask,
    QueueEntry,
)
from app.scheduler.emergency import emergency_ready_at
from app.tests.conftest import seed


def _advance(api, minutes):
    r = api("admin", "POST", "simulation/advance", json={"minutes": minutes})
    assert r.status_code == 200 and r.json()["engine_error"] is None, r.text
    return r.json()


def _create(api, user="er.staff", **body):
    r = api(user, "POST", "emergencies", json={"emergency_type": "stroke", **body})
    assert r.status_code == 201, r.text
    return r.json()


def _approve(api, case):
    act = api("radtech", "GET", "scheduler/plans/active").json()
    r = api("radtech", "POST", f"emergencies/{case['id']}/approve", json={"expected_active_version": act["version"]})
    assert r.status_code == 200, r.text
    return r.json()


def _items(case):
    return {i["kind"]: i for i in case["readiness"]}


@pytest.fixture()
def quiet_day(engine):
    """A synthetic day at 10:00 with no scripted live events."""
    return seed("normal", start=600)


def test_a_prealert_is_routed_for_the_announced_arrival_not_for_now(quiet_day, api):
    now = api("radtech", "GET", "queue/snapshot").json()["clock"]["minute"]
    case = _create(api, eta_min=20, source="ems")
    assert case["status"] == "proposed" and case["prealert"] and case["source"] == "ems"
    assert case["arrived"] is None and case["eta_in_min"] == pytest.approx(20, abs=0.1)
    assert case["door"] == pytest.approx(now + 20, abs=0.01)
    a = case["analysis"]
    room_in = a["optimizer_room_in"]
    assert room_in >= now + 20  # the patient cannot be in the room before arriving
    assert case["predicted_door_to_ct"] == pytest.approx(a["optimizer_scan_start"] - case["door"], abs=0.01)
    assert case["exam_status"] == "pending_approval"


def test_a_future_door_time_needs_a_prealert_from_ems_or_a_referring_hospital(quiet_day, api, db):
    r = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke", "eta_min": 10, "source": "ed"})
    assert r.status_code == 422
    from app.core.errors import ValidationFailed
    from app.models import User
    from app.services import emergency as E
    from app.services.clock import sim_now

    user = db.scalars(select(User).where(User.username == "er.staff")).first()
    now = sim_now(db)
    with pytest.raises(ValidationFailed):
        E.create_emergency(db, user=user, emergency_type="stroke", now=now, door_minute=now.minute + 5)


def test_staff_are_called_in_while_a_prealerted_patient_is_on_the_way():
    spec = replace(C.default_machine_specs()["CT-1"], staff_ready=False)
    at_door = emergency_ready_at(now=600, door=600, ed_prep_min=0, spec=spec)
    announced = emergency_ready_at(now=600, door=610, ed_prep_min=0, spec=spec)
    assert at_door == pytest.approx(600 + spec.transport_from_ed_min + 3.0)
    assert announced == pytest.approx(610 + spec.transport_from_ed_min)  # the call-in ran during the ride
    assert emergency_ready_at(now=600, door=600, ed_prep_min=6, spec=spec) == pytest.approx(at_door + 6)


def test_an_approved_prealert_holds_the_room_and_door_to_ct_starts_at_the_actual_arrival(quiet_day, api, db):
    case = _create(api, eta_min=15, source="ems")
    out = _approve(api, case)
    assert out["exam_status"] == "scheduled" and out["status"] == "approved"  # not at the door yet
    db.expire_all()
    brief = db.scalars(select(Notification).where(Notification.kind == "emergency.briefing")).all()
    assert any(case["code"] in n.title and "held" in n.title for n in brief)
    _advance(api, 12)
    db.expire_all()
    c = db.get(EmergencyCase, case["id"])
    if c.exam.arrived_at is None:
        assert c.status == "approved"
    _advance(api, 25)
    db.expire_all()
    c = db.get(EmergencyCase, case["id"])
    ex = c.exam
    assert ex.arrived_at is not None and c.door_at == ex.arrived_at
    eta_error = (ex.arrived_at - c.expected_door_at).total_seconds() / 60
    assert abs(eta_error) < 15
    assert c.actual_door_to_ct is not None
    assert c.actual_door_to_ct == pytest.approx((ex.scan_start_at - ex.arrived_at).total_seconds() / 60, abs=0.02)
    assert c.actual_door_to_ct < C.MAX_WAIT_MIN[1] + 10  # the held room was ready: no queue in front


def test_readiness_items_delay_the_scan_until_reported_and_only_a_radiologist_waives_egfr(quiet_day, api):
    case = _create(api, emergency_type="pulmonary_embolism", iv_in_situ=False, egfr_available=False)
    items = _items(case)
    assert items["iv_cannulation"]["state"] == "pending" and items["lab_egfr"]["state"] == "pending"
    assert items["screening"]["state"] == "ready" and items["team_briefed"]["state"] == "pending"
    assert case["ed_readiness_min"] == pytest.approx(C.PREP["iv_cannulation"][0] + C.PREP["lab_egfr"][0])
    slow = case["predicted_door_to_ct"]
    assert slow >= case["ed_readiness_min"]

    r = api("nurse", "POST", f"emergencies/{case['id']}/readiness/iv_cannulation", json={"action": "done"})
    assert r.status_code == 200, r.text
    after_iv = r.json()
    assert _items(after_iv)["iv_cannulation"]["state"] == "done"
    assert after_iv["predicted_door_to_ct"] < slow - 3  # re-proposed with the IV line in place

    r = api("er.staff", "POST", f"emergencies/{case['id']}/readiness/lab_egfr", json={"action": "waive", "note": "x"})
    assert r.status_code == 403
    r = api("radiologist", "POST", f"emergencies/{case['id']}/readiness/lab_egfr", json={"action": "waive"})
    assert r.status_code == 422  # a waiver needs a reason
    r = api("radiologist", "POST", f"emergencies/{case['id']}/readiness/lab_egfr",
            json={"action": "waive", "note": "Unstable patient: scan without waiting (synthetic)"})
    assert r.status_code == 200, r.text
    waived = r.json()
    assert _items(waived)["lab_egfr"]["state"] == "waived" and "Unstable" in _items(waived)["lab_egfr"]["note"]
    assert waived["ed_readiness_min"] == 0 and waived["predicted_door_to_ct"] < after_iv["predicted_door_to_ct"] - 10
    r = api("nurse", "POST", f"emergencies/{case['id']}/readiness/iv_cannulation", json={"action": "done"})
    assert r.status_code == 409


def test_the_stroke_pathway_does_not_wait_for_egfr_and_says_so(quiet_day, api):
    case = _create(api, eta_min=10, source="ems", egfr_available=False)
    item = _items(case)["lab_egfr"]
    assert item["state"] == "not_awaited" and "protocol" in item["note"]
    assert case["ed_readiness_min"] == 0


def test_readiness_work_runs_while_the_routing_awaits_approval(quiet_day, api, db):
    case = _create(api, emergency_type="pulmonary_embolism", iv_in_situ=False)
    _advance(api, 9)
    db.expire_all()
    ex = db.get(ExaminationOrder, case["exam_id"])
    tasks = {t.kind: t for t in ex.prep_tasks}
    assert ex.status == "pending_approval"
    assert tasks["iv_cannulation"].status == "done"  # the ED placed the line meanwhile
    assert tasks["ed_transport"].status == "pending"  # but nobody moves the patient before approval
    out = _approve(api, api("radtech", "GET", f"emergencies/{case['id']}").json())
    db.expire_all()
    t = db.scalars(select(PreparationTask).where(PreparationTask.exam_id == ex.id,
                                                 PreparationTask.kind == "ed_transport")).one()
    assert out["exam_status"] == "arrived" and t.status == "in_progress"


def test_eta_updates_and_the_manual_arrival(quiet_day, api):
    case = _create(api, eta_min=10, source="referral")
    r = api("er.staff", "POST", f"emergencies/{case['id']}/eta", json={"eta_min": 25})
    assert r.status_code == 200, r.text
    later = r.json()
    assert later["door"] == pytest.approx(case["door"] + 15, abs=0.01)
    assert later["proposed_plan_id"] != case["proposed_plan_id"]  # the open proposal was recomputed
    r = api("er.staff", "POST", f"emergencies/{case['id']}/arrived")
    assert r.status_code == 200, r.text
    here = r.json()
    assert here["arrived"] is not None and here["eta_in_min"] is None
    assert here["door"] == pytest.approx(here["arrived"], abs=0.01)
    assert api("er.staff", "POST", f"emergencies/{case['id']}/arrived").status_code == 409
    assert api("er.staff", "POST", f"emergencies/{case['id']}/eta", json={"eta_min": 5}).status_code == 409


def test_standing_down_a_prealert_releases_the_held_room(quiet_day, api, db):
    case = _approve(api, _create(api, eta_min=20, source="ems"))
    db.expire_all()
    q = db.scalars(select(QueueEntry).where(QueueEntry.exam_id == case["exam_id"])).one()
    assert q.status == "waiting"
    r = api("er.staff", "POST", f"emergencies/{case['id']}/stand-down", json={"reason": "Diverted to the stroke centre"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled" and r.json()["exam_status"] == "cancelled"
    db.expire_all()
    assert db.get(QueueEntry, q.id).status == "removed"
    assert api("er.staff", "POST", f"emergencies/{case['id']}/stand-down", json={"reason": "again"}).status_code == 409
    snap = api("radtech", "GET", "queue/snapshot").json()
    assert all(x["exam_id"] != case["exam_id"] for xs in snap["queue"].values() for x in xs)
    assert snap["kpis"]["targets"]["stood_down"] == 1


def test_a_patient_in_the_room_cannot_be_stood_down(quiet_day, api, db):
    case = _approve(api, _create(api))
    for _ in range(8):
        _advance(api, 3)
        db.expire_all()
        if db.get(ExaminationOrder, case["exam_id"]).room_in_at is not None:
            break
    r = api("er.staff", "POST", f"emergencies/{case['id']}/stand-down", json={"reason": "test"})
    assert r.status_code == 409


def test_targets_count_todays_emergencies_against_the_department_settings(quiet_day, api, db):
    snap = api("radtech", "GET", "queue/snapshot").json()
    t0 = snap["kpis"]["targets"]
    assert t0["door_to_ct_target_min"] == 25 and t0["ct_within_target_min"] == 60
    case = _approve(api, _create(api, eta_min=5, source="ems"))
    _advance(api, 30)
    t = api("radtech", "GET", "queue/snapshot").json()["kpis"]["targets"]
    assert t["prealerted"] == t0["prealerted"] + 1 and t["scanned"] >= t0["scanned"] + 1
    db.expire_all()
    assert db.get(EmergencyCase, case["id"]).actual_door_to_ct is not None
    done = sorted(c.actual_door_to_ct for c in db.scalars(select(EmergencyCase)).all() if c.actual_door_to_ct is not None)
    assert t["scanned"] == len(done) and t["door_to_ct_met"] == sum(1 for d in done if d <= 25)
    assert t["ct_within_met"] == sum(1 for d in done if d <= 60)


def test_unknown_readiness_is_treated_as_unconfirmed_pending_not_ready(quiet_day, api):
    """Not known (null) readiness must never be recorded as ready — it stays pending until confirmed."""
    case = _create(api, emergency_type="pulmonary_embolism", iv_in_situ=None, contrast_screened=None,
                   egfr_available=None)
    items = _items(case)
    for kind in ("iv_cannulation", "screening", "lab_egfr"):
        assert items[kind]["state"] == "pending", kind
        assert "not yet confirmed" in (items[kind]["note"] or ""), kind
    expected_prep = C.PREP["iv_cannulation"][0] + C.PREP["screening"][0] + C.PREP["lab_egfr"][0]
    assert case["ed_readiness_min"] == pytest.approx(expected_prep)


def test_emergency_notifications_use_plain_language_never_raw_both_idle(engine, api, db):
    """When both CT rooms are idle, notifications and events must say so in plain words, not raw 'both_idle'."""
    seed("normal", start=460)  # 07:40 before scheduled scans start, so both rooms are genuinely idle
    case = _create(api, emergency_type="stroke", iv_in_situ=True, contrast_screened=True, egfr_available=True)
    assert case["case_type"] == "both_idle"
    db.expire_all()
    notes = db.scalars(select(Notification).where(Notification.kind == "emergency.awaiting_approval")).all()
    assert notes
    assert all("both_idle" not in n.body for n in notes)
    assert any("both CT rooms free" in n.body for n in notes)


def test_department_settings_are_validated_versioned_and_restricted(engine, api):
    s = api("nurse", "GET", "department/settings").json()
    assert s["opening"] == "08:00" and s["closing"] == "20:00" and s["door_to_ct_target_min"] == 25
    assert api("nurse", "PUT", "department/settings", json={"door_to_ct_target_min": 20}).status_code == 403
    assert api("radiologist", "PUT", "department/settings",
               json={"door_to_ct_target_min": 90, "ct_within_target_min": 60}).status_code == 422
    assert api("admin", "PUT", "department/settings", json={"opening_min": 1000, "closing_min": 1100}).status_code == 422
    r = api("radiologist", "PUT", "department/settings",
            json={"door_to_ct_target_min": 20, "expected_version": s["row_version"]})
    assert r.status_code == 200, r.text
    v = r.json()["row_version"]
    assert r.json()["door_to_ct_target_min"] == 20
    stale = api("admin", "PUT", "department/settings", json={"door_to_ct_target_min": 30, "expected_version": v - 1})
    assert stale.status_code == 409
    r = api("admin", "PUT", "department/settings", json={"door_to_ct_target_min": 25, "expected_version": v})
    assert r.status_code == 200 and r.json()["door_to_ct_target_min"] == 25


def test_a_held_room_goes_to_the_emergency_once_it_is_ready_not_to_a_routine_patient(engine, api, db):
    # Seed 2 at 10:34: the room is held while the pre-alerted patient gets an IV line in the ED; the emergency
    # becomes ready in the same simulation step in which a routine patient is ready a few seconds earlier.
    seed("normal", start=634, seed_=2)
    case = _approve(api, _create(api, eta_min=15, source="ems", iv_in_situ=False, contrast_screened=False,
                                 egfr_available=False))
    _advance(api, 50)
    db.expire_all()
    ex = db.get(ExaminationOrder, case["exam_id"])
    assert ex.ready_at is not None and ex.room_in_at is not None
    jumped = db.scalars(select(ExaminationOrder).where(
        ExaminationOrder.assigned_machine_id == ex.assigned_machine_id, ExaminationOrder.id != ex.id,
        ExaminationOrder.room_in_at >= ex.ready_at, ExaminationOrder.room_in_at < ex.room_in_at)).all()
    assert jumped == [], [(j.patient.pseudo_id, j.room_in_at) for j in jumped]
