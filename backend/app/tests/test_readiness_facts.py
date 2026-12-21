"""The readiness card's facts: what was reported (and by whom, how, when), what was checked against the original,
and what differs. 'Not known' is never 'no'; a reported value never counts as checked; a 'yes' to a contrast reaction
or kidney disease reaches a radiologist before the contrast screen counts as done."""

from __future__ import annotations

from app.models import Notification, Patient, PreparationTask, TransferCase
from app.tests.conftest import seed

BASE = "cases/transfer"


def _referral(api, db, urgency="urgent", accept=True) -> TransferCase:
    r = api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": "cta", "contrast": True,
                                                         "urgency": urgency})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    if accept:
        r = api("coordinator.b", "POST", f"transfers/{tid}/accept", json={"accepting_physician": "Dr. Test (synthetic)"})
        assert r.status_code == 200, r.text
    db.expire_all()
    return db.get(TransferCase, tid)


def _report(api, tid, key, value, user="coordinator.b", channel="phone", **kw):
    return api(user, "POST", f"{BASE}/{tid}/readiness/{key}/report", json={"value": value, "channel": channel, **kw})


def _check(api, tid, key, matches=True, original=None, user="nurse"):
    body = {"matches": matches} | ({"original_value": original} if original is not None else {})
    return api(user, "POST", f"{BASE}/{tid}/readiness/{key}/check", json=body)


def _fact(api, tid, key, user="nurse"):
    view = api(user, "GET", f"{BASE}/{tid}")
    assert view.status_code == 200, view.text
    return next(f for f in view.json()["facts"] if f["key"] == key)


def _task(db, tr, kind):
    db.expire_all()
    return next((t for t in db.get(TransferCase, tr.id).exam.prep_tasks if t.kind == kind), None)


def test_every_item_starts_not_known(api, engine, db):
    seed()
    tr = _referral(api, db)
    facts = api("nurse", "GET", f"{BASE}/{tr.id}").json()["facts"]
    assert [f["key"] for f in facts] == ["prev_contrast_reaction", "kidney_risk", "egfr", "iv_line", "weight", "outside_imaging"]
    assert all(f["state"] == "not_known" and f["value"] is None for f in facts)


def test_report_then_check_moves_reported_to_checked_and_records_who(api, engine, db):
    seed()
    tr = _referral(api, db)
    r = _report(api, tr.id, "egfr", {"value": 58, "test_date": "15 ธ.ค."}, channel="line", note="LINE group 14:12")
    assert r.status_code == 200, r.text
    f = _fact(api, tr.id, "egfr")
    assert f["state"] == "reported" and f["value"] == {"value": 58.0, "test_date": "15 ธ.ค."}
    assert f["channel"] == "line" and f["source_note"] == "LINE group 14:12"
    assert f["recorded_by"] and f["checked_by"] is None
    assert _check(api, tr.id, "egfr").status_code == 200
    f = _fact(api, tr.id, "egfr")
    assert f["state"] == "checked" and f["checked_by"] and f["checked_at"]
    db.expire_all()
    p = db.get(Patient, tr.patient_id)
    assert p.egfr == 58.0 and p.egfr_recent is True


def test_differs_keeps_both_values_and_notifies_radiologists(api, engine, db):
    seed()
    tr = _referral(api, db)
    _report(api, tr.id, "weight", {"kg": 72})
    r = _check(api, tr.id, "weight", matches=False, original={"kg": 96})
    assert r.status_code == 200, r.text
    f = _fact(api, tr.id, "weight")
    assert f["state"] == "differs" and f["value"] == {"kg": 96.0} and f["reported_value"] == {"kg": 72.0}
    db.expire_all()
    assert db.get(Patient, tr.patient_id).weight_kg == 96.0
    notes = db.query(Notification).filter(Notification.audience == "staff", Notification.title.contains(tr.code)).all()
    assert any("differ" in (n.title + n.body).lower() for n in notes)


def test_report_never_overwrites_a_checked_value(api, engine, db):
    seed()
    tr = _referral(api, db)
    _report(api, tr.id, "iv_line", {"text": "20G left arm"})
    _check(api, tr.id, "iv_line")
    r = _report(api, tr.id, "iv_line", {"text": "18G right arm"}, user="coordinator.b")
    assert r.status_code == 409, r.text
    assert _fact(api, tr.id, "iv_line")["value"] == {"text": "20G left arm"}


def test_yes_answer_holds_screening_until_radiologist_acknowledges(api, engine, db):
    seed()
    tr = _referral(api, db)
    _report(api, tr.id, "prev_contrast_reaction", "yes")
    _report(api, tr.id, "kidney_risk", "no")
    assert _task(db, tr, "screening").status != "done"
    notes = db.query(Notification).filter(Notification.title.contains(tr.code)).all()
    assert any("contrast reaction" in (n.title + n.body).lower() for n in notes)
    assert api("nurse", "POST", f"{BASE}/{tr.id}/readiness/prev_contrast_reaction/acknowledge").status_code == 403
    r = api("radiologist", "POST", f"{BASE}/{tr.id}/readiness/prev_contrast_reaction/acknowledge")
    assert r.status_code == 200, r.text
    assert _task(db, tr, "screening").status == "done"
    assert _fact(api, tr.id, "prev_contrast_reaction")["ack_by"]


def test_unknown_answer_stays_not_known_and_never_no(api, engine, db):
    seed()
    tr = _referral(api, db)
    _report(api, tr.id, "prev_contrast_reaction", "unknown")
    db.expire_all()
    assert db.get(Patient, tr.patient_id).contrast_allergy is None
    f = _fact(api, tr.id, "prev_contrast_reaction")
    assert f["value"] == "unknown" and f["state"] == "reported"
    assert _task(db, tr, "screening").status != "done"  # an unknown answer does not complete the screen


def test_hold_until_checked_keeps_tasks_pending_until_checked(api, engine, db):
    seed()
    cur = api("radiologist", "GET", "department/settings").json()
    r = api("radiologist", "PUT", "department/settings", json={
        "readiness_rules": {"referral_urgent": {"await_egfr": True, "hold_until": "checked"}},
        "expected_version": cur["row_version"]})
    assert r.status_code == 200, r.text
    try:
        tr = _referral(api, db)
        _report(api, tr.id, "egfr", {"value": 70, "test_date": None})
        assert _task(db, tr, "lab_egfr").status != "done"
        _check(api, tr.id, "egfr")
        assert _task(db, tr, "lab_egfr").status == "done"
    finally:
        cur = api("radiologist", "GET", "department/settings").json()
        api("radiologist", "PUT", "department/settings", json={"readiness_rules": cur["readiness_rule_defaults"],
                                                               "expected_version": cur["row_version"]})


def test_sync_never_overrides_a_task_completed_by_a_person(api, engine, db):
    seed()
    tr = _referral(api, db)
    task = _task(db, tr, "iv_cannulation")
    task.status, task.note = "waived", "waived by radiologist: scan without line (synthetic)"
    db.commit()
    _report(api, tr.id, "iv_line", {"text": "20G left arm"})
    t2 = _task(db, tr, "iv_cannulation")
    assert t2.status == "waived" and t2.note.startswith("waived by radiologist")


def test_reported_items_complete_their_prep_tasks_with_the_source(api, engine, db):
    seed()
    tr = _referral(api, db)
    _report(api, tr.id, "egfr", {"value": 58, "test_date": "15 ธ.ค."}, channel="line")
    _report(api, tr.id, "iv_line", {"text": "20G left arm"}, channel="phone")
    egfr, iv = _task(db, tr, "lab_egfr"), _task(db, tr, "iv_cannulation")
    assert egfr.status == "done" and "line" in egfr.note
    assert iv.status == "done" and "phone" in iv.note


def test_outside_imaging_repeat_needs_a_reason_and_only_radiologist_decides(api, engine, db):
    seed()
    tr = _referral(api, db)
    _report(api, tr.id, "outside_imaging", {"text": "CT brain 13:10 (CD)"})
    url = f"{BASE}/{tr.id}/outside-imaging/decision"
    assert api("nurse", "POST", url, json={"choice": "use"}).status_code == 403
    assert api("radiologist", "POST", url, json={"choice": "repeat"}).status_code == 422
    r = api("radiologist", "POST", url, json={"choice": "repeat", "reason": "CD unreadable; no CTA phase"})
    assert r.status_code == 200, r.text
    d = api("nurse", "GET", f"{BASE}/{tr.id}").json()["outside_imaging_decision"]
    assert d["choice"] == "repeat" and d["reason"] == "CD unreadable; no CTA phase" and d["by"]


def test_nurse_checks_but_cannot_decide_and_coordinator_reports_but_cannot_check(api, engine, db):
    seed()
    tr = _referral(api, db)
    assert _report(api, tr.id, "weight", {"kg": 70}, user="nurse").status_code == 200
    assert _check(api, tr.id, "weight", user="coordinator.b").status_code == 403
    assert _check(api, tr.id, "weight", user="nurse").status_code == 200
    assert _report(api, tr.id, "weight", {"kg": 70}, user="analyst").status_code == 403


def test_referring_coordinator_cannot_open_another_hospitals_case(api, engine, db):
    seed()
    r = api("coordinator.b", "POST", "transfers", json={"referring_code": "HOSP-C", "protocol": "brain"})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    assert api("coordinator.a", "GET", f"{BASE}/{tid}").status_code in (403, 404)
    assert _report(api, tid, "weight", {"kg": 70}, user="coordinator.a").status_code in (403, 404)


def test_referring_hospital_does_not_open_the_ct_case_of_its_own_referral(api, engine, db):
    """The case is the receiving CT department's working record (PDPA minimum necessary): the referring hospital
    sees its referral's status, not the card, the checks or the timeline, and cannot write to them."""
    seed()
    r = api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": "brain"})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    assert api("coordinator.a", "GET", f"{BASE}/{tid}").status_code == 403
    assert api("coordinator.a", "GET", f"{BASE}/{tid}/audit").status_code == 403
    assert _report(api, tid, "weight", {"kg": 70}, user="coordinator.a").status_code == 403
    assert api("coordinator.b", "GET", f"{BASE}/{tid}").status_code == 200


def test_timeline_times_are_on_the_departments_clock(api, engine, db):
    """"Entered" on a case timeline is the department's operational clock, as on the card, never the server's wall
    clock (they differ whenever the clock is simulated: a timeline once showed a 36-minute entry delay that never
    happened). The test clock does not run, so every entry sits within minutes of the card's own time."""
    from datetime import datetime
    seed()
    tr = _referral(api, db)
    assert _report(api, tr.id, "weight", {"kg": 70}).status_code == 200
    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke", "eta_min": 20, "source": "ems"}).json()
    r = api("er.staff", "POST", f"cases/emergency/{case['id']}/readiness/weight/report",
            json={"value": {"kg": 70}, "channel": "crew"})
    assert r.status_code == 200, r.text
    for path in (f"{BASE}/{tr.id}", f"cases/emergency/{case['id']}"):
        view = api("nurse", "GET", path).json()
        card_time = datetime.fromisoformat(next(f for f in view["facts"] if f["key"] == "weight")["recorded_at"])
        items = view["timeline"]
        assert any(i["what"] == "readiness.report" for i in items), path
        for i in items:
            entered = datetime.fromisoformat(i["recorded_at"])
            assert abs((entered - card_time).total_seconds()) <= 300, (path, i["what"], i["recorded_at"], card_time)
            if i["what"] == "readiness.report":
                assert entered == card_time, (path, i)


def test_a_new_day_never_lends_a_wiped_cases_history_to_a_new_case(api, engine, db):
    """Resetting the synthetic day deletes cases and patients but keeps the audit log, and SQLite reuses the freed
    ids: a case must show only its own history, never the rows of a wiped case that had the same id."""
    import pytest

    seed()
    old = _referral(api, db)
    assert _report(api, old.id, "weight", {"kg": 70}).status_code == 200
    old_id = old.id
    seed()
    db.expire_all()
    while db.get(TransferCase, old_id) is None:
        r = api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": "brain"})
        assert r.status_code == 201, r.text
        if r.json()["id"] > old_id:
            pytest.skip("this database does not reuse ids")
        db.expire_all()
    view = api("nurse", "GET", f"{BASE}/{old_id}").json()
    assert not [i for i in view["timeline"] if i["what"] == "readiness.report"], view["timeline"]
    assert sum(i["what"] == "transfer.create" for i in view["timeline"]) <= 1, view["timeline"]
    assert not [i for i in api("nurse", "GET", f"{BASE}/{old_id}/audit").json()["items"] if i["action"] == "readiness.report"]


def test_invalid_values_are_refused(api, engine, db):
    seed()
    tr = _referral(api, db)
    assert _report(api, tr.id, "egfr", {"value": 900}).status_code == 422
    assert _report(api, tr.id, "prev_contrast_reaction", "maybe").status_code == 422
    assert _report(api, tr.id, "weight", {"kg": 70}, channel="pigeon").status_code == 422
    assert _report(api, tr.id, "blood_type", "A").status_code in (404, 422)


def test_case_audit_lists_every_fact_change_in_order(api, engine, db):
    seed()
    tr = _referral(api, db)
    _report(api, tr.id, "weight", {"kg": 72})
    _check(api, tr.id, "weight", matches=False, original={"kg": 96})
    rows = api("nurse", "GET", f"{BASE}/{tr.id}/audit").json()["items"]
    actions = [r["action"] for r in rows]
    assert actions.index("readiness.report") < actions.index("readiness.check")
    assert all(r["user"] for r in rows)


def test_emergency_case_has_a_card_too(api, engine, db):
    seed()
    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "pulmonary_embolism", "eta_min": 20,
                                                         "source": "ems", "egfr_available": None}).json()
    r = api("er.staff", "POST", f"cases/emergency/{case['id']}/readiness/egfr/report",
            json={"value": {"value": 64, "test_date": "today"}, "channel": "crew"})
    assert r.status_code == 200, r.text
    view = api("nurse", "GET", f"cases/emergency/{case['id']}").json()
    assert next(f for f in view["facts"] if f["key"] == "egfr")["state"] == "reported"
    db.expire_all()
    ex_tasks = db.query(PreparationTask).filter(PreparationTask.exam_id == case["exam_id"]).all()
    assert next(t for t in ex_tasks if t.kind == "lab_egfr").status == "done"
