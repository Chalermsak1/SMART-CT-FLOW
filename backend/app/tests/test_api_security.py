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


def test_referring_coordinator_sees_only_own_referrals_pdpa(day, api, client, tokens):
    """PDPA minimum-necessary: Hospital A's coordinator sees only Hospital A's referrals, never Hospital B's CT queue."""
    # Ensure at least one Hospital A and one Hospital C referral exist.
    tr_a = api("coordinator.a", "POST", "transfers", json={
        "referring_code": "HOSP-A", "protocol": "brain", "contrast": False, "urgency": "urgent", "departure_in_min": 10,
    })
    assert tr_a.status_code == 201, tr_a.text
    tr_c = api("coordinator.b", "POST", "transfers", json={
        "referring_code": "HOSP-C", "protocol": "chest", "contrast": False, "urgency": "urgent", "departure_in_min": 10,
    })
    assert tr_c.status_code == 201, tr_c.text

    # Snapshot is strictly scoped to Hospital A's referrals.
    snap = api("coordinator.a", "GET", "queue/snapshot").json()
    assert snap["scope"] == "referring"
    assert snap["machines"] == [] and snap["queue"] == {}
    assert snap["prep"]["upcoming"] == [] and snap["emergencies"] == [] and snap["schedule"]["pending"] == []
    assert snap["transfers"] and all(t["referring"]["code"] == "HOSP-A" for t in snap["transfers"])

    # Hospital B's internal queue, machines, emergencies, DICOM, shadow, analytics and schedule plans are blocked.
    for path in ("queue", "machines", "machines/CT-1", "emergencies", "scheduler/plans", "scheduler/plans/active",
                 "dicom/status", "dicom/worklist", "shadow/results", "shadow/report", "analytics/kpis",
                 "analytics/process-mining"):
        assert api("coordinator.a", "GET", path).status_code == 403, path

    # Operational event stream is strictly scoped to Hospital A's own transfer events.
    ev_items = api("coordinator.a", "GET", "events?limit=50").json()["items"]
    assert all(e["category"] == "transfer" for e in ev_items)
    assert api("coordinator.a", "GET", "events?category=queue").json()["items"] == []

    # Patients & examinations only return Hospital A's own patients.
    hosp_a_id = tr_a.json()["referring"]["id"]
    pats = api("coordinator.a", "GET", "patients?limit=200").json()["items"]
    assert pats and all(p["hospital_id"] == hosp_a_id for p in pats)

    # Transfers list only shows HOSP-A; accessing HOSP-C's transfer or accepting is forbidden.
    trs = api("coordinator.a", "GET", "transfers?limit=200").json()["items"]
    assert trs and all(t["referring"]["code"] == "HOSP-A" for t in trs)
    assert api("coordinator.a", "GET", f"transfers/{tr_c.json()['id']}").status_code == 403
    assert api("coordinator.a", "POST", f"transfers/{tr_a.json()['id']}/accept",
               json={"accepting_physician": "Dr. Referring"}).status_code == 403
    assert api("coordinator.a", "POST", "transfers", json={
        "referring_code": "HOSP-C", "protocol": "brain", "contrast": False,
    }).status_code == 403
    # FHIR R4 resources belonging to Hospital C are also blocked to Hospital A's coordinator.
    assert api("coordinator.a", "GET", f"/fhir/r4/Task/{tr_c.json()['fhir_task_id']}").status_code == 403

    # WebSocket snapshot is also strictly referral-scoped.
    token_a = tokens["coordinator.a"]["Authorization"].split()[1]
    with client.websocket_connect("/ws/operations") as ws:
        ws.send_json({"type": "auth", "token": token_a})
        assert ws.receive_json()["type"] == "hello"
        ws_snap = ws.receive_json()
        assert ws_snap["type"] == "snapshot"
        assert ws_snap["data"]["scope"] == "referring"
        assert ws_snap["data"]["machines"] == [] and ws_snap["data"]["queue"] == {}
        assert all(t["referring"]["code"] == "HOSP-A" for t in ws_snap["data"]["transfers"])


def test_audit_log_is_append_only_across_orm_sql_and_api(day, api, db):
    """Referral P0 #5: AuditLog is strictly append-only — existing records cannot be overwritten or deleted."""
    import pytest
    from sqlalchemy import delete, select, text, update
    from sqlalchemy.exc import DBAPIError  # the trigger's refusal: IntegrityError on SQLite, ProgrammingError on
    # PostgreSQL (the app handles neither specially: either way the write fails)

    from app.models import AuditLog, ImmutableAuditLogError, User
    from app.services.audit import audit

    admin_user = db.scalars(select(User).where(User.username == "admin")).first()
    entry = audit(db, user=admin_user, action="security.append_only_check", entity_type="system", entity_id="1",
                  detail={"immutable": True})
    db.commit()
    entry_id = entry.id
    original_action = entry.action

    # 1. ORM update is rejected before flush/update.
    row = db.get(AuditLog, entry_id)
    row.action = "tampered.action"
    with pytest.raises(ImmutableAuditLogError, match="append-only"):
        db.commit()
    db.rollback()

    # 2. ORM delete is rejected before flush/delete.
    row = db.get(AuditLog, entry_id)
    db.delete(row)
    with pytest.raises(ImmutableAuditLogError, match="append-only"):
        db.commit()
    db.rollback()

    # 3. Bulk SQLAlchemy UPDATE bypassing the ORM unit-of-work is rejected by the DB trigger.
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(update(AuditLog).where(AuditLog.id == entry_id).values(action="tampered.sql").execution_options(synchronize_session=False))
        db.commit()
    db.rollback()

    # 4. Bulk SQLAlchemy DELETE and raw SQL DELETE are rejected by the DB trigger.
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(delete(AuditLog).where(AuditLog.id == entry_id).execution_options(synchronize_session=False))
        db.commit()
    db.rollback()

    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("DELETE FROM audit_logs WHERE id = :id"), {"id": entry_id})
        db.commit()
    db.rollback()

    # 5. HTTP API exposes no update or delete endpoints on /audit.
    assert api("admin", "DELETE", "audit").status_code == 405
    assert api("admin", "PUT", "audit", json={}).status_code == 405
    assert api("admin", "DELETE", f"audit/{entry_id}").status_code in (404, 405)

    # Original record remains untouched.
    db.expire_all()
    kept = db.get(AuditLog, entry_id)
    assert kept is not None and kept.action == original_action and kept.detail == {"immutable": True}
