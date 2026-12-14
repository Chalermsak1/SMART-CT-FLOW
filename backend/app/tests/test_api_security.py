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
