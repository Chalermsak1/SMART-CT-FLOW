"""FHIR R4-shaped mock integration: mapping, structural validation, referral exchange."""

from __future__ import annotations

from app.integrations.fhir import mapping as F
from app.integrations.fhir.validator import operation_outcome, validate_resource


def _bundle(api, db, referring_code: str = "HOSP-A"):
    from sqlalchemy import select

    from app.models import Hospital, TransferCase

    tr = db.scalars(select(TransferCase).limit(1)).first()
    ref = db.scalars(select(Hospital).where(Hospital.code == referring_code)).one()
    rec = db.get(Hospital, tr.receiving_hospital_id)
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


# --- Inbound interoperability: a HIS-style Patient (shaped like Synthea output) --------------------------------
HIS_PATIENT = {
    "resourceType": "Patient", "id": "4c0e3b1a-9f1d-4e0b-8d5e-2f4c1a7b9e01",
    "meta": {"profile": ["http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient"]},
    "text": {"status": "generated", "div": "<div xmlns=\"http://www.w3.org/1999/xhtml\">Ada Testerberg</div>"},
    "extension": [
        {"url": "http://hl7.org/fhir/StructureDefinition/patient-mothersMaidenName", "valueString": "Maidenova"},
        {"url": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-birthsex", "valueCode": "F"}],
    "identifier": [
        {"system": "https://github.com/synthetichealth/synthea", "value": "4c0e3b1a-9f1d-4e0b-8d5e-2f4c1a7b9e01"},
        {"type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": "MR"}]},
         "system": "http://hospital.smarthealthit.org", "value": "MRN-77123"},
        {"type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": "SS"}]},
         "system": "http://hl7.org/fhir/sid/us-ssn", "value": "999-12-3456"}],
    "name": [{"use": "official", "family": "Testerberg", "given": ["Ada"]}],
    "telecom": [{"system": "phone", "value": "555-123-4567", "use": "home"}],
    "gender": "female", "birthDate": "1948-03-02",
    "address": [{"line": ["123 Synthetic Lane"], "city": "Springfield", "postalCode": "01104"}],
}
SECRETS = ("Testerberg", "Maidenova", "MRN-77123", "999-12-3456", "555-123-4567", "123 Synthetic Lane", "1948-03-02")


def _his_referral(egfr_code: str = "98979-8", bundle_type: str = "transaction") -> dict:
    pat_url = f"urn:uuid:{HIS_PATIENT['id']}"
    obs = [{"resourceType": "Observation", "status": "final",
            "code": {"coding": [{"system": "http://loinc.org", "code": code}]}, "subject": {"reference": pat_url},
            "valueQuantity": {"value": value, "unit": unit}}
           for code, value, unit in ((F.LOINC_WEIGHT, 61.4, "kg"), (egfr_code, 48.0, "mL/min/{1.73_m2}"))]
    sr = {"resourceType": "ServiceRequest", "status": "active", "intent": "order", "priority": "urgent",
          "code": {"coding": [{"system": F.PROTOCOL_SYSTEM, "code": "cta"}]}, "subject": {"reference": pat_url},
          "requester": {"reference": "Organization/HOSP-A"}}
    return {"resourceType": "Bundle", "type": bundle_type, "entry": [
        {"fullUrl": pat_url, "resource": HIS_PATIENT, "request": {"method": "POST", "url": "Patient"}},
        {"fullUrl": "urn:uuid:sr-1", "resource": sr, "request": {"method": "POST", "url": "ServiceRequest"}},
        *({"fullUrl": f"urn:uuid:obs-{i}", "resource": o, "request": {"method": "POST", "url": "Observation"}}
          for i, o in enumerate(obs))]}


def test_eGFR_is_read_under_every_common_LOINC_code():
    for code in ("98979-8", "62238-1", "33914-3", "48642-3", "48643-1"):
        assert F.parse_referral_bundle(_his_referral(code))["egfr"] == 48.0, code
    assert F.parse_referral_bundle(_his_referral("2160-0"))["egfr"] is None  # creatinine is not an eGFR


def test_age_band_comes_from_birth_date_when_no_band_is_sent():
    from datetime import date

    assert F.parse_referral_bundle(_his_referral(), on=date(2026, 12, 14))["age_band"] == "70-79"  # 78
    assert F.parse_referral_bundle(_his_referral(), on=date(2028, 3, 2))["age_band"] == "80+"  # 80th birthday


def test_his_referral_creates_a_transfer_without_keeping_identifiers(day, api, db):
    import json

    from sqlalchemy import select

    from app.models import IntegrationMessage, Patient, TransferCase

    r = api("coordinator.a", "POST", "/fhir/r4", json=_his_referral())
    assert r.status_code == 200, r.text
    task_id = r.json()["entry"][0]["response"]["location"].split("/", 1)[1]
    tr = db.scalars(select(TransferCase).where(TransferCase.fhir_task_id == task_id)).one()
    out = api("radiologist", "GET", f"/api/v1/transfers/{tr.id}/fhir").json()
    pat = next(x for x in out["resources"] if x["resourceType"] == "Patient")
    assert {e["url"]: e.get("valueString") for e in pat["extension"]}[F.EXT_AGE_BAND] in ("70-79", "80+")
    assert tr.patient.egfr == 48.0 and tr.patient.weight_kg == 61.4
    stored = json.dumps([out, api("radiologist", "GET", f"/api/v1/transfers/{tr.id}").json(),
                         [m.payload for m in db.scalars(select(IntegrationMessage)).all()],
                         [p.clinical_note for p in db.scalars(select(Patient)).all()]])
    assert not [s for s in SECRETS if s in stored]


def test_rejected_referral_is_logged_without_direct_identifiers(day, api, db):
    import json

    from sqlalchemy import select

    from app.models import IntegrationMessage

    r = api("coordinator.a", "POST", "/fhir/r4", json=_his_referral(bundle_type="collection"))
    assert r.status_code == 422
    msg = db.scalars(select(IntegrationMessage).order_by(IntegrationMessage.id.desc())).first()
    assert msg is not None and not msg.valid
    dumped = json.dumps(msg.payload)
    assert not [s for s in SECRETS if s in dumped]
    pat = next(e["resource"] for e in msg.payload["entry"] if e["resource"]["resourceType"] == "Patient")
    assert pat["gender"] == "female" and "text" not in pat  # structure kept for troubleshooting, identity removed


def test_task_dates_share_the_simulated_timeline(day, db):
    """FHIR Task inv-1 (lastModified >= authoredOn). Both dates must come from the simulated clock: the database's
    wall-clock write time falls before the request whenever the simulation runs ahead of real time."""
    from datetime import datetime, timedelta

    from sqlalchemy import select

    from app.core.timeutil import utcnow
    from app.models import Hospital, TransferCase

    tr = db.scalars(select(TransferCase).limit(1)).first()
    ref, rec = db.get(Hospital, tr.referring_hospital_id), db.get(Hospital, tr.receiving_hospital_id)
    try:
        tr.requested_at = utcnow() + timedelta(hours=6)  # simulated day ahead of the wall clock
        tr.accepted_at, tr.patient_ready_at = tr.requested_at + timedelta(minutes=5), None
        tr.departed_at = tr.requested_at + timedelta(minutes=40)
        tr.arrived_at = tr.ct_ready_at = tr.cancelled_at = None
        task = F.task_resource(tr, tr.patient, ref, rec)
        authored, modified = (datetime.fromisoformat(task[k]) for k in ("authoredOn", "lastModified"))
        assert modified >= authored
        assert modified == tr.departed_at  # the latest status change on the simulated timeline
        assert validate_resource(task).ok
    finally:
        db.rollback()


def test_validator_enforces_task_inv_1():
    task = {"resourceType": "Task", "status": "requested", "intent": "order",
            "authoredOn": "2026-12-15T15:00:00+07:00", "lastModified": "2026-12-15T09:00:00+07:00"}
    out = validate_resource(task)
    assert not out.ok and "inv-1" in operation_outcome(out)["issue"][0]["diagnostics"]
    assert validate_resource(task | {"lastModified": "2026-12-15T08:00:00Z"}).ok  # same instant as 15:00+07:00
    assert validate_resource(task | {"lastModified": "2026-12-15"}).ok  # partial date: not comparable, not flagged


def test_other_and_unknown_gender_are_not_stored_as_female():
    for gender, stored in (("female", "F"), ("male", "M"), ("other", "O"), ("unknown", "U"), (None, "U")):
        bundle = _his_referral()
        pat = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Patient")
        pat = {k: v for k, v in pat.items() if k != "gender"} | ({"gender": gender} if gender else {})
        bundle["entry"][0]["resource"] = pat
        assert F.parse_referral_bundle(bundle)["sex"] == stored, gender


def test_patient_resource_gender_round_trips_other_and_unknown(day, db):
    from sqlalchemy import select

    from app.models import Patient

    p = db.scalars(select(Patient).limit(1)).first()
    try:
        for sex, gender in (("F", "female"), ("M", "male"), ("O", "other"), ("U", "unknown")):
            p.sex = sex
            res = F.patient_resource(p, None)
            assert res["gender"] == gender and validate_resource(res).ok
    finally:
        db.rollback()


def test_observation_search_is_dated_on_the_simulated_clock(day, db, api):
    from datetime import datetime

    from sqlalchemy import select

    from app.models import Patient
    from app.services.clock import sim_now

    p = db.scalars(select(Patient).where(Patient.egfr.is_not(None)).limit(1)).first()
    logical = F.fhir_id("px", p.pseudo_id[3:])
    for ref in (f"Patient/{logical}", logical, p.pseudo_id):  # the pseudonym as stored (PX-...) works too
        assert api("radtech", "GET", f"/fhir/r4/Observation?patient={ref}").json()["total"] == 2, ref
    obs = [e["resource"] for e in api("radtech", "GET", f"/fhir/r4/Observation?patient={logical}").json()["entry"]]
    now = sim_now(db).utc
    for o in obs:
        assert abs((datetime.fromisoformat(o["effectiveDateTime"]) - now).total_seconds()) < 120, o["id"]


def test_patient_registration_records_sex_as_unknown_unless_given(day, api):
    r = api("er.staff", "POST", "/api/v1/patients", json={"category": "OPD"})
    assert r.status_code == 201 and r.json()["sex"] == "U"
    r = api("er.staff", "POST", "/api/v1/patients", json={"category": "OPD", "sex": "O"})
    assert r.status_code == 201 and r.json()["sex"] == "O"
    assert api("er.staff", "POST", "/api/v1/patients", json={"category": "OPD", "sex": "X"}).status_code == 422
