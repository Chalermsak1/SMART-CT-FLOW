"""Department rules: what each pathway waits for before a contrast scan, set by the department (radiologist or chief
radiographer), audited, and used for new cases. The defaults reproduce the behaviour before rules existed."""

from __future__ import annotations

from app.models import EmergencyCase
from app.tests.conftest import seed


def _settings(api, user="radtech"):
    r = api(user, "GET", "department/settings")
    assert r.status_code == 200, r.text
    return r.json()


def _put(api, body, user="radiologist"):
    cur = _settings(api)
    return api(user, "PUT", "department/settings", json={**body, "expected_version": cur["row_version"]})


def _reset(api):
    cur = _settings(api)
    api("radiologist", "PUT", "department/settings", json={"readiness_rules": cur["readiness_rule_defaults"],
                                                       "iv_request_text": "", "expected_version": cur["row_version"]})


def test_default_rules_reproduce_current_behaviour(api, engine):
    seed()
    s = _settings(api)
    rules = s["readiness_rules"]
    assert rules["stroke"] == {"await_egfr": False, "hold_until": "reported"}
    assert rules["trauma"] == {"await_egfr": False, "hold_until": "reported"}
    for p in ("pulmonary_embolism", "acute_abdomen", "referral_urgent", "referral_semi_urgent"):
        assert rules[p] == {"await_egfr": True, "hold_until": "reported"}, p
    assert s["readiness_rules_confirmed"] is False
    assert s["iv_request_text"] is None


def test_radiologist_changes_a_pathway_rule_and_it_applies_to_new_cases(api, engine, db):
    seed()
    r = _put(api, {"readiness_rules": {"pulmonary_embolism": {"await_egfr": False, "hold_until": "reported"}}},
             user="radiologist")
    assert r.status_code == 200, r.text
    assert r.json()["readiness_rules"]["pulmonary_embolism"]["await_egfr"] is False
    assert r.json()["readiness_rules"]["acute_abdomen"]["await_egfr"] is True  # others unchanged
    assert r.json()["readiness_rules_confirmed"] is True
    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "pulmonary_embolism", "eta_min": 20,
                                                         "source": "ems", "egfr_available": None}).json()
    egfr = next(i for i in case["readiness"] if i["kind"] == "lab_egfr")
    assert egfr["state"] == "not_awaited"
    _reset(api)
    case2 = api("er.staff", "POST", "emergencies", json={"emergency_type": "pulmonary_embolism", "eta_min": 20,
                                                          "source": "ems", "egfr_available": None}).json()
    assert next(i for i in case2["readiness"] if i["kind"] == "lab_egfr")["state"] == "pending"
    assert db.get(EmergencyCase, case["id"]) is not None


def test_only_department_settings_holders_edit_rules(api, engine):
    seed()
    for user in ("nurse", "er.staff", "coordinator.b"):
        r = _put(api, {"readiness_rules": {"stroke": {"await_egfr": True, "hold_until": "reported"}}}, user=user)
        assert r.status_code == 403, (user, r.text)


def test_rule_change_is_audited_with_before_and_after(api, engine):
    seed()
    r = _put(api, {"readiness_rules": {"trauma": {"await_egfr": True, "hold_until": "checked"}},
                   "iv_request_text": "เบอร์ 18 ข้อพับแขนขวา"})
    assert r.status_code == 200, r.text
    rows = api("admin", "GET", "audit", params={"action": "department.settings"}).json()["items"]
    detail = str(rows[0]["detail"])
    assert "trauma" in detail and "checked" in detail and "เบอร์ 18" in detail
    _reset(api)


def test_unknown_pathway_or_value_is_refused(api, engine):
    seed()
    assert _put(api, {"readiness_rules": {"broken_leg": {"await_egfr": True, "hold_until": "reported"}}}).status_code == 422
    assert _put(api, {"readiness_rules": {"stroke": {"await_egfr": True, "hold_until": "maybe"}}}).status_code == 422
    assert _put(api, {"readiness_rules": {"stroke": {"await_egfr": "yes", "hold_until": "reported"}}}).status_code == 422
    assert _put(api, {"iv_request_text": "x" * 121}).status_code == 422


def test_referral_pathway_rule_decides_whether_a_referral_waits_for_egfr(api, engine, db):
    from app.models import TransferCase

    seed()
    body = {"referring_code": "HOSP-A", "protocol": "cta", "contrast": True, "urgency": "urgent"}
    r = api("coordinator.a", "POST", "transfers", json=body)
    assert r.status_code == 201, r.text
    tr = db.get(TransferCase, r.json()["id"])
    assert "lab_egfr" in {t.kind for t in tr.exam.prep_tasks}  # default: urgent referrals wait for a result
    assert _put(api, {"readiness_rules": {"referral_urgent": {"await_egfr": False, "hold_until": "reported"}}}).status_code == 200
    r = api("coordinator.a", "POST", "transfers", json=body)
    db.expire_all()
    tr2 = db.get(TransferCase, r.json()["id"])
    assert "lab_egfr" not in {t.kind for t in tr2.exam.prep_tasks}
    _reset(api)
