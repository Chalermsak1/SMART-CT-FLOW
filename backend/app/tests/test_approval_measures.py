"""A-06 (H-01, H-18): every proposal's outcome, overrides, and the time emergencies wait for a decision are recorded and
reported, so over-reliance and slow approvals can be seen. Counts and minutes only: no patient identifiers."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import EmergencyCase, ScheduleApproval, SchedulePlan
from app.services.approval_measures import PlanRow, Rows, compute
from app.tests.conftest import seed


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


def _approve(api, case_id):
    act = api("radtech", "GET", "scheduler/plans/active").json()
    r = api("radiologist", "POST", f"emergencies/{case_id}/approve", json={"expected_active_version": act["version"]})
    assert r.status_code == 200, r.text
    return r.json()


def _report(api, user="radiologist"):
    r = api(user, "GET", "analytics/approval-measures")
    assert r.status_code == 200, r.text
    return r.json()


def test_exact_counts_and_waits_on_hand_built_rows():
    rows = Rows(escalate_min=3, escalations=1, waiting_now=[1.0, 2.5], plans=[
        PlanRow("emergency", "approved", 2.0, override=True, waited_min=2.0, decided_role="radiologist", quick=True),
        PlanRow("emergency", "rejected", 1.0, waited_min=4.0, decided_role="radiologist"),
        PlanRow("emergency", "expired", None),
        PlanRow("reoptimize", "approved", 5.0, decided_role="radiologic_technologist"),
        PlanRow("reoptimize", "waiting", None),
    ])
    out = compute(rows)
    assert out["by_kind"]["emergency"] == {"proposed": 3, "approved": 1, "rejected": 1, "rolled_back": 0, "expired": 1,
                                           "waiting": 0, "decision": {"n": 2, "median_min": 1.5, "p90_min": 1.9}}
    assert out["by_kind"]["reoptimize"]["waiting"] == 1 and out["by_kind"]["reoptimize"]["approved"] == 1
    assert out["emergency_wait"] == {"n": 2, "median_min": 3.0, "p90_min": 3.8, "max_min": 4.0, "over_limit": 1,
                                     "limit_min": 3}
    assert out["waiting_now"] == {"n": 2, "longest_min": 2.5}
    assert out["escalations"] == 1
    assert out["overrides"] == {"proposed": 1, "approved": 1}
    assert out["decisions_by_role"] == {"radiologist": {"approved": 1, "rejected": 1, "rolled_back": 0},
                                        "radiologic_technologist": {"approved": 1, "rejected": 0, "rolled_back": 0}}
    assert out["quick_approvals"] == {"approved": 2, "quick": 1, "within_seconds": 10}


def test_an_empty_day_reports_zeros_without_errors():
    out = compute(Rows(escalate_min=3))
    assert out["by_kind"] == {} and out["emergency_wait"]["n"] == 0 and out["emergency_wait"]["max_min"] is None
    assert out["waiting_now"] == {"n": 0, "longest_min": None} and out["quick_approvals"]["approved"] == 0


def test_a_room_forced_away_from_the_software_pick_is_recorded_as_an_override(quiet_day, api, db):
    case = _create(api)
    pick = case["recommended_machine"]
    other = "CT-1" if pick == "CT-2" else "CT-2"
    forced = api("er.staff", "POST", f"emergencies/{case['id']}/preview", json={"force_machine": other})
    assert forced.status_code == 200, forced.text
    db.expire_all()
    plan = db.get(SchedulePlan, forced.json()["proposed_plan_id"])
    assert plan.solver["override"] == {"forced_machine": other, "software_pick": pick}
    same = api("er.staff", "POST", f"emergencies/{case['id']}/preview", json={"force_machine": pick}).json()
    db.expire_all()
    assert "override" not in db.get(SchedulePlan, same["proposed_plan_id"]).solver  # forcing the software's own pick
    again = api("er.staff", "POST", f"emergencies/{case['id']}/preview", json={"force_machine": other}).json()
    db.expire_all()
    assert db.get(SchedulePlan, again["proposed_plan_id"]).solver["override"]["software_pick"] == pick  # kept across
    before = _report(api)["overrides"]
    _approve(api, case["id"])
    after = _report(api)["overrides"]
    assert after["approved"] == before["approved"] + 1


def test_the_report_counts_each_outcome_the_emergency_waits_and_who_decided(quiet_day, api, db):
    before = _report(api)
    a, b = _create(api), _create(api)
    _advance(api, 2)
    _approve(api, a["id"])  # waited 2 min; b's proposal was based on the replaced schedule, so it expires and is re-proposed
    _advance(api, 2)
    r = api("radiologist", "POST", f"emergencies/{b['id']}/reject", json={"reason": "check the other room first"})
    assert r.status_code == 200, r.text  # b waited 4 min, past the 3-minute default: escalated once
    _create(api)
    _advance(api, 1)
    out = _report(api)
    em, em0 = out["by_kind"]["emergency"], before["by_kind"].get("emergency", {})
    assert em["approved"] - em0.get("approved", 0) == 1 and em["rejected"] - em0.get("rejected", 0) == 1
    assert em["expired"] - em0.get("expired", 0) >= 1 and em["waiting"] - em0.get("waiting", 0) == 1
    assert out["emergency_wait"]["n"] - before["emergency_wait"]["n"] == 2
    assert out["emergency_wait"]["max_min"] == pytest.approx(4.0, abs=0.01)
    assert out["emergency_wait"]["over_limit"] - before["emergency_wait"]["over_limit"] == 1
    assert out["waiting_now"]["n"] == 1 and out["waiting_now"]["longest_min"] == pytest.approx(1.0, abs=0.01)
    assert out["escalations"] - before["escalations"] == 1
    role, role0 = out["decisions_by_role"]["radiologist"], before["decisions_by_role"].get("radiologist", {})
    assert role["approved"] - role0.get("approved", 0) == 1 and role["rejected"] - role0.get("rejected", 0) == 1
    db.expire_all()
    waits = sorted(d.waited_min for d in db.scalars(select(ScheduleApproval).where(ScheduleApproval.waited_min.is_not(None))))
    assert waits[-2:] == pytest.approx([2.0, 4.0], abs=0.01)
    text = str(out)
    codes = [c.code for c in db.scalars(select(EmergencyCase))] + [c.patient.pseudo_id for c in db.scalars(select(EmergencyCase))]
    assert not any(code in text for code in codes)


def test_an_approval_within_seconds_of_its_proposal_is_counted_as_quick(quiet_day, api, db):
    case = _create(api)
    _approve(api, case["id"])
    db.expire_all()
    c = db.get(EmergencyCase, case["id"])
    plan = db.get(SchedulePlan, c.approved_plan_id)
    decision = db.scalars(select(ScheduleApproval).where(ScheduleApproval.plan_id == plan.id)).one()
    quick = _report(api)["quick_approvals"]["quick"]
    decision.decided_at = plan.created_at + timedelta(seconds=60)  # as if the approver had looked for a minute
    db.commit()
    assert _report(api)["quick_approvals"]["quick"] == quick - 1


def test_the_report_needs_the_analytics_permission(quiet_day, api):
    assert api("nurse", "GET", "analytics/approval-measures").status_code == 403
    assert api("er.staff", "GET", "analytics/approval-measures").status_code == 403
