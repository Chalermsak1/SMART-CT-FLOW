"""Mock FHIR R4 endpoint (Hospital B). Structural validation + mapping only; not a certified FHIR server."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import ops_write, referring_hospital_id, require
from app.core.permissions import Perm
from app.core.timeutil import utcnow
from app.database.session import get_db
from app.integrations.fhir import mapping as F
from app.integrations.fhir.validator import operation_outcome, validate_resource
from app.models import AuditLog, Hospital, IntegrationMessage, Patient, TransferCase, User
from app.services import transfers as T
from app.services.clock import sim_now

router = APIRouter(prefix="/fhir/r4", tags=["fhir (mock)"])
FHIR_JSON = "application/fhir+json"


def _fhir(content: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(content, status_code=status, media_type=FHIR_JSON)


def _not_found(rt: str, rid: str) -> JSONResponse:
    return _fhir({"resourceType": "OperationOutcome", "issue": [
        {"severity": "error", "code": "not-found", "diagnostics": f"{rt}/{rid} not found"}]}, 404)


def _forbidden(msg: str = "Referring-hospital coordinators may only access their own hospital's referrals") -> JSONResponse:
    return _fhir({"resourceType": "OperationOutcome", "issue": [
        {"severity": "error", "code": "forbidden", "diagnostics": msg}]}, 403)


@router.get("/metadata", summary="CapabilityStatement (mock)")
def metadata() -> JSONResponse:
    types = ["Patient", "ServiceRequest", "Task", "Encounter", "Observation", "AuditEvent", "Organization"]
    return _fhir({
        "resourceType": "CapabilityStatement", "status": "draft", "kind": "instance", "fhirVersion": "4.0.1",
        "date": utcnow().date().isoformat(), "format": ["json"],
        "software": {"name": "Smart CT Flow mock FHIR adapter", "version": "0.1.0"},
        "implementation": {"description": "Synthetic demo endpoint: structural validation and mapping only. "
                                          "Not validated against a production HIS or certified FHIR server."},
        "rest": [{"mode": "server", "resource": [{"type": t, "interaction": [{"code": "read"}]} for t in types],
                  "interaction": [{"code": "transaction"}],
                  "operation": [{"name": "validate", "definition": "http://hl7.org/fhir/OperationDefinition/Resource-validate"}]}],
    })


@router.post("/$validate", summary="Structural validation of a resource or Bundle -> OperationOutcome")
def validate(resource: dict = Body(...), _: User = Depends(require(Perm.READ_OPERATIONS))) -> JSONResponse:
    issues = validate_resource(resource)
    return _fhir(operation_outcome(issues), 200 if issues.ok else 422)


@router.post("", summary="Receive a referral transaction Bundle from Hospital A (creates a transfer)")
def transaction(bundle: dict = Body(...), db: Session = Depends(get_db),
                user: User = Depends(require(Perm.MANAGE_TRANSFERS))) -> JSONResponse:
    issues = validate_resource(bundle)
    if bundle.get("resourceType") != "Bundle" or bundle.get("type") != "transaction":
        issues.error("Bundle.type", "expected a transaction Bundle", "structure")
    if not issues.ok:
        db.add(IntegrationMessage(direction="inbound", resource_type=str(bundle.get("resourceType")),
                                  logical_id=str(bundle.get("id")), payload=F.redact_identifiers(bundle), valid=False,
                                  errors=[i["diagnostics"] for i in operation_outcome(issues)["issue"]]))
        db.commit()
        return _fhir(operation_outcome(issues), 422)
    try:
        fields = F.parse_referral_bundle(bundle, on=sim_now(db).day)
    except ValueError as exc:
        return _fhir({"resourceType": "OperationOutcome", "issue": [
            {"severity": "error", "code": "business-rule", "diagnostics": str(exc)}]}, 422)
    ref_code = fields.pop("referring_code") or (user.hospital.code if user.hospital else None)
    ref_hosp = db.scalars(select(Hospital).where(Hospital.code == ref_code, Hospital.role == "referring")).first() if ref_code else None
    if ref_code is None or ref_hosp is None:
        return _fhir({"resourceType": "OperationOutcome", "issue": [
            {"severity": "error", "code": "business-rule", "diagnostics": "requester must be a referring Organization"}]}, 422)
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None and ref_hosp.id != ref_hosp_id:
        return _forbidden("You may only submit referrals for your own hospital")
    with ops_write():
        kw = {k: v for k, v in fields.items() if v is not None}
        tr = T.create_transfer(db, user=user, now=sim_now(db), referring_code=ref_code, via="fhir", **kw)
        db.commit()
        return _fhir({
            "resourceType": "Bundle", "type": "transaction-response",
            "entry": [{"response": {"status": "201 Created", "location": f"Task/{tr.fhir_task_id}"}},
                      {"response": {"status": "201 Created", "location": f"ServiceRequest/{tr.fhir_service_request_id}"}}],
        }, 200)


def _pseudo(rid: str) -> str:
    """FHIR logical id px-3bcz <-> pseudonym PX-3BCZ."""
    return "PX-" + rid[3:].upper() if rid.lower().startswith("px-") else rid.upper()


def _transfer_by(db: Session, col, rid: str) -> TransferCase | None:  # noqa: ANN001
    return db.scalars(select(TransferCase).where(col == rid)).first()


@router.get("/Task/{rid}")
def get_task(rid: str, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_CLINICAL))) -> JSONResponse:
    tr = _transfer_by(db, TransferCase.fhir_task_id, rid)
    if tr is None:
        return _not_found("Task", rid)
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None and tr.referring_hospital_id != ref_hosp_id:
        return _forbidden()
    return _fhir(F.task_resource(tr, tr.patient, db.get(Hospital, tr.referring_hospital_id), db.get(Hospital, tr.receiving_hospital_id)))


@router.get("/ServiceRequest/{rid}")
def get_sr(rid: str, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_CLINICAL))) -> JSONResponse:
    tr = _transfer_by(db, TransferCase.fhir_service_request_id, rid)
    if tr is None:
        return _not_found("ServiceRequest", rid)
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None and tr.referring_hospital_id != ref_hosp_id:
        return _forbidden()
    return _fhir(F.service_request(tr.exam, tr.patient, db.get(Hospital, tr.referring_hospital_id),
                                   db.get(Hospital, tr.receiving_hospital_id), rid, tr.clinical_summary))


@router.get("/Encounter/{rid}")
def get_encounter(rid: str, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_CLINICAL))) -> JSONResponse:
    tr = db.scalars(select(TransferCase).where(TransferCase.code == rid.removeprefix("enc-").upper())).first()
    if tr is None:
        return _not_found("Encounter", rid)
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None and tr.referring_hospital_id != ref_hosp_id:
        return _forbidden()
    return _fhir(F.encounter_resource(tr, tr.patient, db.get(Hospital, tr.referring_hospital_id), db.get(Hospital, tr.receiving_hospital_id)))


@router.get("/Patient/{rid}")
def get_patient(rid: str, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_CLINICAL))) -> JSONResponse:
    p = db.scalars(select(Patient).where(Patient.pseudo_id == _pseudo(rid))).first()
    if p is None:
        return _not_found("Patient", rid)
    ref_hosp_id = referring_hospital_id(user)
    if ref_hosp_id is not None and p.hospital_id != ref_hosp_id:
        return _forbidden()
    return _fhir(F.patient_resource(p, db.get(Hospital, p.hospital_id)))


@router.get("/Observation", summary="Search Observations by patient pseudo id")
def search_obs(patient: str, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_CLINICAL))) -> JSONResponse:
    p = db.scalars(select(Patient).where(Patient.pseudo_id == _pseudo(patient.removeprefix("Patient/")))).first()
    ref_hosp_id = referring_hospital_id(user)
    if p is not None and ref_hosp_id is not None and p.hospital_id != ref_hosp_id:
        return _forbidden()
    obs = F.observations(p, sim_now(db).utc) if p else []  # dated on the simulated timeline, like Task
    return _fhir({"resourceType": "Bundle", "type": "searchset", "total": len(obs),
                  "entry": [{"resource": o} for o in obs]})


@router.get("/AuditEvent", summary="Recent audit trail as FHIR AuditEvent resources")
def audit_events(_count: int = 20, db: Session = Depends(get_db), _: User = Depends(require(Perm.READ_AUDIT))) -> JSONResponse:
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(_count, 100))).all()
    return _fhir({"resourceType": "Bundle", "type": "searchset", "total": len(rows),
                  "entry": [{"resource": F.audit_event(r)} for r in rows]})
