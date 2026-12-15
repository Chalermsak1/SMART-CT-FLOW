"""Active scans are never interrupted; only unstarted exams are rescheduled."""

from __future__ import annotations

from sqlalchemy import select

from app.models import ExaminationOrder, ScanSession


def _started(db):
    return db.scalars(select(ExaminationOrder).where(ExaminationOrder.status.in_(("in_room", "scanning", "turnover")))).all()


def test_started_exam_cannot_be_cancelled_or_reprioritised(day, api, db):
    ex = _started(db)[0]
    assert api("radtech", "POST", f"examinations/{ex.id}/cancel").status_code == 403  # RBAC first
    r = api("radiologist", "POST", f"examinations/{ex.id}/cancel")
    assert r.status_code == 422 and r.json()["error"]["code"] == "safety_violation"
    r = api("radiologist", "PUT", f"examinations/{ex.id}/priority", json={"priority": 1, "reason": "test"})
    assert r.status_code == 422


def test_plans_lock_started_exams_on_their_machine(day, api, db):
    started = {e.id: e.assigned_machine_id for e in _started(db)}
    assert started
    p = api("radtech", "POST", "scheduler/optimize", json={"reason": "lock test"}).json()
    rows = {a["exam_id"]: a for a in p["assignments"]}
    for eid, m in started.items():
        if eid in rows:
            assert rows[eid]["locked"] and rows[eid]["machine_id"] == m
    unstarted_moves = [a for a in p["assignments"] if not a["locked"]]
    assert unstarted_moves  # only unstarted exams are re-timed / moved


def test_emergency_waits_for_active_scan_to_finish(day, api, db):
    act = api("radtech", "GET", "scheduler/plans/active").json()
    r = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke"})
    assert r.status_code == 201, r.text
    case = r.json()
    m = case["recommended_machine"]
    sess = db.scalars(select(ScanSession).where(ScanSession.machine_id == m, ScanSession.status == "active")).first()
    plan = api("radtech", "GET", f"scheduler/plans/{case['proposed_plan_id']}").json()
    mine = next(a for a in plan["assignments"] if a["exam_id"] == case["exam_id"])
    if sess is not None:
        blocking = next(a for a in plan["assignments"] if a["exam_id"] == sess.exam_id)
        assert mine["start_min"] >= blocking["end_min"] - 0.11
    ok = api("radtech", "POST", f"emergencies/{case['id']}/approve", json={"expected_active_version": act["version"]})
    assert ok.status_code == 200, ok.text
    if sess is not None:
        db.expire_all()
        assert db.get(ScanSession, sess.id).status == "active"  # untouched by the reroute


def test_machine_down_does_not_abort_active_scan(day, api, db):
    sess = db.scalars(select(ScanSession).where(ScanSession.machine_id == "CT-1", ScanSession.status == "active")).first()
    r = api("radtech", "PUT", "machines/CT-1/status", json={"status": "down", "reason": "test fault", "expected_minutes": 20})
    assert r.status_code == 200, r.text
    assert r.json()["proposed_plan"] is not None  # downtime triggers a proposal, not an automatic change
    if sess is not None:
        db.expire_all()
        assert db.get(ScanSession, sess.id).status == "active"
    api("radtech", "PUT", "machines/CT-1/status", json={"status": "available"})


def test_a_proposal_never_shows_the_next_patient_starting_inside_an_active_exam(day, api, db):
    """The locked row of an active exam must end when the planner expects its room to be free, whatever phase the
    exam is in. Here one exam runs faster than predicted and is already in turnover: room-in + P50 lies well after
    the room's predicted free time, and the proposal used to draw the next patient starting inside the exam."""
    from datetime import timedelta

    from app.services.clock import sim_now

    sess = db.scalars(select(ScanSession).where(ScanSession.status == "active")).first()
    ex = db.get(ExaminationOrder, sess.exam_id)
    now = sim_now(db).utc
    ex.status, ex.room_in_at = "turnover", now - timedelta(minutes=1)
    ex.scan_start_at, ex.scan_end_at = now - timedelta(minutes=0.6), now - timedelta(minutes=0.1)
    db.commit()
    p = api("radtech", "POST", "scheduler/optimize", json={"reason": "fast exam"}).json()
    mine = [a for a in p["assignments"] if a["machine_id"] == sess.machine_id]
    active = next(a for a in mine if a["exam_id"] == ex.id)
    nxt = min((a for a in mine if not a["locked"]), key=lambda a: a["start_min"])
    assert nxt["start_min"] >= active["end_min"] - 0.11, (active, nxt)
