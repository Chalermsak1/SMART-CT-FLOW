"""Authentication, RBAC, restricted medical data, validation and audit trail."""

from __future__ import annotations


def test_requires_authentication(client, engine):
    assert client.get("/api/v1/queue").status_code == 401
    assert client.get("/api/v1/queue", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong-password"})
    assert r.status_code == 401


def test_role_permissions(day, api):
    assert api("analyst", "POST", "emergencies", json={"emergency_type": "stroke"}).status_code == 403
    assert api("nurse", "POST", "scheduler/optimize", json={"reason": "nope"}).status_code == 403
    assert api("coordinator.a", "PUT", "machines/CT-1/status", json={"status": "down"}).status_code == 403
    assert api("analyst", "POST", "simulation/advance", json={"minutes": 5}).status_code == 403
    assert api("admin", "GET", "audit").status_code == 200
    assert api("nurse", "GET", "audit").status_code == 403
    denied = api("admin", "GET", "audit?outcome=denied").json()
    assert denied["total"] >= 1  # denials are audited


def test_clinical_fields_redacted_for_analyst(day, api):
    a = api("analyst", "GET", "patients?limit=5").json()["items"][0]
    assert a["clinical_fields_redacted"] and "egfr" not in a and "clinical_note" not in a
    n = api("nurse", "GET", "patients?limit=5").json()["items"][0]
    assert not n["clinical_fields_redacted"] and "egfr" in n
    snap = api("analyst", "GET", "queue/snapshot").json()
    assert all(t["clinical_summary"] is None for t in snap["transfers"])


def test_input_validation(day, api):
    assert api("er.staff", "POST", "emergencies", json={"emergency_type": "flu"}).status_code == 422
    assert api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke", "evil": 1}).status_code == 422
    r = api("analyst", "POST", "ai/predict/duration", json={"protocol": "cta", "contrast": False})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_failed"


def test_audit_trail_records_decisions(day, api):
    act = api("radtech", "GET", "scheduler/plans/active").json()
    p = api("radtech", "POST", "scheduler/optimize", json={"reason": "audit"}).json()
    api("radtech", "POST", f"scheduler/plans/{p['id']}/approve", json={"expected_active_version": act["version"]})
    rows = api("admin", "GET", "audit?action=schedule").json()["items"]
    actions = {r["action"] for r in rows}
    assert {"schedule.proposed", "schedule.approved"} <= actions, actions


def test_only_authorised_staff_set_clinical_priority_or_approve_an_emergency(day, api, db):
    """Hazards H-06 and H-14: clinical priority and emergency routing are decided by authorised staff only."""
    from sqlalchemy import select

    from app.models import ExaminationOrder

    ex = db.scalars(select(ExaminationOrder).where(ExaminationOrder.status == "scheduled",
                                                   ExaminationOrder.is_emergency.is_(False))).first()
    body = {"priority": 1, "reason": "clinical review"}
    for role in ("radtech", "nurse", "er.staff", "coordinator.a", "analyst"):
        assert api(role, "PUT", f"examinations/{ex.id}/priority", json=body).status_code == 403, role
    assert api("radiologist", "PUT", f"examinations/{ex.id}/priority", json={"priority": 1}).status_code == 422  # reason
    assert api("radiologist", "PUT", f"examinations/{ex.id}/priority", json=body).status_code == 200

    act = api("radtech", "GET", "scheduler/plans/active").json()["version"]
    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke"}).json()
    for role in ("er.staff", "nurse", "coordinator.a", "analyst"):
        r = api(role, "POST", f"emergencies/{case['id']}/approve", json={"expected_active_version": act})
        assert r.status_code == 403, role
    assert api("radtech", "GET", f"emergencies/{case['id']}").json()["status"] == "proposed"


def test_production_refuses_the_published_password_and_a_missing_or_short_secret(monkeypatch):
    """Hazard H-14: a production server must not start with the demo password or a weak token secret."""
    import pytest

    from app.core.config import DEFAULT_DEMO_PASSWORD, Settings

    for var in ("SMARTCT_JWT_SECRET", "SMARTCT_JWT_SECRET_FILE", "SMARTCT_DEMO_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    prod = {"_env_file": None, "environment": "production"}
    own = "not-the-published-one"
    with pytest.raises(ValueError, match="SMARTCT_DEMO_PASSWORD"):
        Settings(**prod, jwt_secret="p" * 40, demo_password=DEFAULT_DEMO_PASSWORD)
    with pytest.raises(ValueError, match="SMARTCT_JWT_SECRET must be set"):
        Settings(**prod, demo_password=own)
    with pytest.raises(ValueError, match="at least 32"):
        Settings(**prod, jwt_secret="too-short", demo_password=own)
    assert Settings(**prod, jwt_secret="p" * 40, demo_password=own).environment == "production"
