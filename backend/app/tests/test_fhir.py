"""FHIR R4-shaped mock integration: mapping, structural validation, referral exchange."""

from __future__ import annotations

from app.integrations.fhir import mapping as F
from app.integrations.fhir.validator import operation_outcome, validate_resource


def _bundle(api, db):
    from sqlalchemy import select

    from app.models import Hospital, TransferCase

    tr = db.scalars(select(TransferCase).limit(1)).first()
    ref, rec = db.get(Hospital, tr.referring_hospital_id), db.get(Hospital, tr.receiving_hospital_id)
    return F.referral_bundle(patient=F.patient_resource(tr.patient, ref),
                             service_request=F.service_request(tr.exam, tr.patient, ref, rec, "sr-x", "synthetic"),
                             observations_=F.observations(tr.patient), task=F.task_resource(tr, tr.patient, ref, rec))


def test_generated_resources_validate(day, api, db):
    b = _bundle(api, db)
    issues = validate_resource(b)
    assert issues.ok, operation_outcome(issues)
    types = {e["resource"]["resourceType"] for e in b["entry"]}
    assert {"Patient", "ServiceRequest", "Task", "Observation"} <= types
    pat = next(e["resource"] for e in b["entry"] if e["resource"]["resourceType"] == "Patient")
    assert "name" not in pat and "birthDate" not in pat  # pseudonymised
    assert any(s.get("code") == "PSEUDED" for s in pat["meta"]["security"])


def test_invalid_resources_are_rejected():
    bad = {"resourceType": "Patient", "gender": "robot"}
    out = operation_outcome(validate_resource(bad))
    assert out["resourceType"] == "OperationOutcome" and out["issue"][0]["severity"] == "error"
    assert not validate_resource({"resourceType": "Task", "status": "requested"}).ok  # missing intent
    assert not validate_resource({"resourceType": "Unknown"}).ok


def test_mapping_round_trip(day, api, db):
    fields = F.parse_referral_bundle(_bundle(api, db))
    assert fields["protocol"] in ("brain", "chest", "abdomen", "cta") and fields["referring_code"].startswith("HOSP-")


def test_fhir_endpoints(day, client, api, db):
    assert client.get("/fhir/r4/metadata").json()["fhirVersion"] == "4.0.1"
    r = api("radtech", "POST", "/fhir/r4/$validate", json={"resourceType": "Patient", "gender": "robot"})
    assert r.status_code == 422 and r.headers["content-type"].startswith("application/fhir+json")
    b = _bundle(api, db)
    r = api("coordinator.a", "POST", "/fhir/r4", json=b)
    assert r.status_code == 200, r.text
    loc = r.json()["entry"][0]["response"]["location"]
    task = api("radtech", "GET", f"/fhir/r4/{loc}")
    assert task.status_code == 200 and task.json()["resourceType"] == "Task" and validate_resource(task.json()).ok
    assert api("analyst", "GET", f"/fhir/r4/{loc}").status_code == 403  # clinical resource
    r = api("coordinator.a", "POST", "/fhir/r4", json={"resourceType": "Bundle", "type": "transaction", "entry": [{}]})
    assert r.status_code == 422
