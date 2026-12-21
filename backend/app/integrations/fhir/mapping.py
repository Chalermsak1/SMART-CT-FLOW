"""Mapping between internal entities and FHIR R4-shaped resources (mock integration).

The resources follow FHIR R4 structure but have not been conformance-tested
against a real HIS / FHIR server. Codes under ``urn:smartct:*`` are local.
"""

from __future__ import annotations

import copy
from datetime import date, datetime

from app.core import catalog as C
from app.core.timeutil import to_local_iso, utcnow
from app.models import AuditLog, ExaminationOrder, Hospital, Patient, TransferCase

PSEUDO_SYSTEM = "urn:smartct:pseudo-id"
PROTOCOL_SYSTEM = "urn:smartct:protocol"
EXT_CONTRAST = "urn:smartct:contrast"
EXT_MOBILITY = "urn:smartct:mobility"
EXT_AGE_BAND = "urn:smartct:age-band"
EXT_ISOLATION = "urn:smartct:isolation"
EXT_IV = "urn:smartct:iv-in-situ"
LOINC_EGFR = "62238-1"
# eGFR is reported under several LOINC terms (CKD-EPI 2021 / CKD-EPI / MDRD variants); all mean mL/min/1.73 m².
EGFR_LOINC = frozenset({"98979-8", "62238-1", "33914-3", "48642-3", "48643-1"})
LOINC_WEIGHT = "29463-7"
SECURITY_PSEUDED = {"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationValue", "code": "PSEUDED",
                    "display": "pseudonymized"}
SYNTHETIC_TAG = {"system": "urn:smartct:tags", "code": "synthetic", "display": "Synthetic demo data"}
TASK_STATUS = {"requested": "requested", "accepted": "accepted", "patient_ready": "ready", "departed": "in-progress",
               "arrived": "in-progress", "ct_ready": "in-progress", "scanned": "completed", "cancelled": "cancelled"}


# Patient.sex holds F / M / O (other) / U (unknown): FHIR administrative-gender, one letter each.
GENDER_FROM_SEX = {"F": "female", "M": "male", "O": "other", "U": "unknown"}
SEX_FROM_GENDER = {v: k for k, v in GENDER_FROM_SEX.items()}


def _iso(dt: datetime | None) -> str | None:
    return to_local_iso(dt) if dt else None


def fhir_id(prefix: str, value: str | int) -> str:
    return f"{prefix}-{str(value).lower()}".replace("_", "-")


def org_ref(h: Hospital | None) -> dict:
    return {"reference": f"Organization/{h.code}", "display": h.name} if h else {"display": "unknown"}


def organization(h: Hospital) -> dict:
    return {"resourceType": "Organization", "id": h.code, "name": h.name,
            "meta": {"tag": [SYNTHETIC_TAG]}}


def patient_resource(p: Patient, hospital: Hospital | None) -> dict:
    return {
        "resourceType": "Patient", "id": fhir_id("px", p.pseudo_id[3:]),
        "meta": {"security": [SECURITY_PSEUDED], "tag": [SYNTHETIC_TAG]},
        "identifier": [{"system": PSEUDO_SYSTEM, "value": p.pseudo_id}],
        "gender": GENDER_FROM_SEX.get(p.sex, "unknown"),
        "extension": [{"url": EXT_AGE_BAND, "valueString": p.age_band},
                      {"url": EXT_MOBILITY, "valueCode": p.mobility},
                      {"url": EXT_ISOLATION, "valueBoolean": p.isolation},
                      {"url": EXT_IV, "valueBoolean": p.iv_in_situ}],
        "managingOrganization": org_ref(hospital),
    }


def service_request(exam: ExaminationOrder, p: Patient, requester: Hospital | None, performer: Hospital | None,
                    sr_id: str, reason: str | None) -> dict:
    proto = C.PROTOCOLS[exam.protocol_code]
    return {
        "resourceType": "ServiceRequest", "id": sr_id, "meta": {"tag": [SYNTHETIC_TAG]},
        "status": "completed" if exam.status == "completed" else ("revoked" if exam.status == "cancelled" else "active"),
        "intent": "order",
        "priority": {1: "stat", 2: "urgent", 3: "routine"}[exam.priority],
        "category": [{"coding": [{"system": "http://snomed.info/sct", "code": "363679005", "display": "Imaging"}]}],
        "code": {"coding": [{"system": PROTOCOL_SYSTEM, "code": exam.protocol_code, "display": proto["name"]}],
                 "text": f"{proto['name']}{' with contrast' if exam.contrast else ' without contrast'}"},
        "extension": [{"url": EXT_CONTRAST, "valueBoolean": exam.contrast}],
        "subject": {"reference": f"Patient/{fhir_id('px', p.pseudo_id[3:])}"},
        "requester": org_ref(requester), "performer": [org_ref(performer)],
        "authoredOn": _iso(exam.requested_at),
        "identifier": [{"system": "urn:smartct:accession", "value": exam.accession}],
        **({"reasonCode": [{"text": reason}]} if reason else {}),
    }


def task_resource(tr: TransferCase, p: Patient, referring: Hospital | None, receiving: Hospital | None) -> dict:
    out = []
    if tr.predicted_arrival_at:
        out.append({"type": {"text": "predicted-arrival"}, "valueDateTime": _iso(tr.predicted_arrival_at)})
    if tr.predicted_ct_ready_at:
        out.append({"type": {"text": "predicted-ct-ready"}, "valueDateTime": _iso(tr.predicted_ct_ready_at)})
    task = {
        "resourceType": "Task", "id": tr.fhir_task_id or fhir_id("task", tr.code), "meta": {"tag": [SYNTHETIC_TAG]},
        "status": TASK_STATUS.get(tr.status, "requested"), "intent": "order",
        "priority": "urgent" if tr.urgency == "urgent" else "asap",
        "businessStatus": {"text": tr.status.replace("_", " ")},
        "focus": {"reference": f"ServiceRequest/{tr.fhir_service_request_id or fhir_id('sr', tr.code)}"},
        "for": {"reference": f"Patient/{fhir_id('px', p.pseudo_id[3:])}"},
        "authoredOn": _iso(tr.requested_at), "lastModified": _iso(_last_status_change(tr)),
        "requester": org_ref(referring), "owner": org_ref(receiving),
        "description": f"Inter-hospital transfer {tr.code} for CT (synthetic)",
    }
    if tr.departed_at:
        task["executionPeriod"] = {"start": _iso(tr.departed_at), **({"end": _iso(tr.arrived_at)} if tr.arrived_at else {})}
    if out:
        task["output"] = out
    return task


def encounter_resource(tr: TransferCase, p: Patient, referring: Hospital | None, receiving: Hospital | None) -> dict:
    status = "arrived" if tr.status == "arrived" else ("in-progress" if tr.status in ("ct_ready",) else
                                                      "finished" if tr.status == "scanned" else "planned")
    enc = {
        "resourceType": "Encounter", "id": fhir_id("enc", tr.code), "meta": {"tag": [SYNTHETIC_TAG]}, "status": status,
        "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "IMP", "display": "inpatient encounter"},
        "subject": {"reference": f"Patient/{fhir_id('px', p.pseudo_id[3:])}"},
        "serviceProvider": org_ref(receiving),
        "hospitalization": {"origin": org_ref(referring)},
    }
    if tr.arrived_at:
        enc["period"] = {"start": _iso(tr.arrived_at)}
    return enc


def _last_status_change(tr: TransferCase) -> datetime:
    """Latest workflow event on the simulated timeline (the row's updated_at is wall-clock time and would break
    Task inv-1, lastModified >= authoredOn, whenever the simulation runs ahead of real time)."""
    events = (tr.requested_at, tr.accepted_at, tr.patient_ready_at, tr.departed_at, tr.arrived_at, tr.ct_ready_at,
              tr.cancelled_at)
    return max(t for t in events if t is not None)


def observations(p: Patient, when: datetime | None = None) -> list[dict]:
    when_s = _iso(when or utcnow())
    subj = {"reference": f"Patient/{fhir_id('px', p.pseudo_id[3:])}"}
    out = [] if p.weight_kg is None else [{  # a weight nobody recorded is left out, never sent as a guess
        "resourceType": "Observation", "id": fhir_id("obs-wt", p.pseudo_id[3:]), "status": "final",
        "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "vital-signs"}]}],
        "code": {"coding": [{"system": "http://loinc.org", "code": LOINC_WEIGHT, "display": "Body weight"}]},
        "subject": subj, "effectiveDateTime": when_s,
        "valueQuantity": {"value": p.weight_kg, "unit": "kg", "system": "http://unitsofmeasure.org", "code": "kg"},
    }]
    if p.egfr is not None:
        out.append({
            "resourceType": "Observation", "id": fhir_id("obs-egfr", p.pseudo_id[3:]), "status": "final",
            "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}],
            "code": {"coding": [{"system": "http://loinc.org", "code": LOINC_EGFR,
                                 "display": "GFR/BSA.predicted by creatinine-based formula (CKD-EPI)"}]},
            "subject": subj, "effectiveDateTime": when_s,
            "valueQuantity": {"value": p.egfr, "unit": "mL/min/{1.73_m2}", "system": "http://unitsofmeasure.org",
                              "code": "mL/min/{1.73_m2}"},
        })
    return out


def audit_event(row: AuditLog) -> dict:
    action = "C" if any(w in row.action for w in ("create", "propose", "inject")) else (
        "R" if "view" in row.action or "read" in row.action else "U")
    return {
        "resourceType": "AuditEvent", "id": f"audit-{row.id}",
        "type": {"system": "http://terminology.hl7.org/CodeSystem/audit-event-type", "code": "rest",
                 "display": "RESTful Operation"},
        "subtype": [{"system": "urn:smartct:audit-action", "code": row.action}],
        "action": action, "recorded": (row.at.isoformat() if row.at else utcnow().isoformat()),
        "outcome": "0" if row.outcome == "success" else "4",
        "agent": [{"who": {"display": row.username or "system"}, "requestor": True, "role": [{"text": row.role or "system"}]}],
        "source": {"observer": {"display": "Smart CT Flow API (prototype)"}},
        "entity": [{"what": {"display": f"{row.entity_type}/{row.entity_id}"}}] if row.entity_type else [],
    }


def referral_bundle(*, patient: dict, service_request: dict, observations_: list[dict], task: dict) -> dict:
    entries = [patient, service_request, *observations_, task]
    return {
        "resourceType": "Bundle", "type": "transaction", "meta": {"tag": [SYNTHETIC_TAG]},
        "entry": [{"fullUrl": f"urn:smartct:{r['resourceType']}/{r['id']}", "resource": r,
                   "request": {"method": "POST", "url": r["resourceType"]}} for r in entries],
    }


def age_band_from_birth_date(birth: str, on: date) -> str | None:
    """Ten-year band (18-29 … 80+) on ``on``; the birth date itself is not kept (data minimisation)."""
    try:
        b = date.fromisoformat(birth[:10]) if len(birth) >= 10 else date(int(birth[:4]), 7, 1)
    except ValueError:
        return None
    age = on.year - b.year - ((on.month, on.day) < (b.month, b.day))
    for lo, band in ((80, "80+"), (70, "70-79"), (60, "60-69"), (50, "50-59"), (40, "40-49"), (30, "30-39")):
        if age >= lo:
            return band
    return "18-29" if age >= 18 else None


IDENTITY_KEYS = ("name", "telecom", "address", "photo", "contact", "birthDate", "deceasedDateTime",
                 "maritalStatus", "communication", "link", "text")


def redact_identifiers(payload: dict) -> dict:
    """Copy of an inbound FHIR payload safe to log: Patient-like resources keep only gender, our pseudonym and
    our own extensions; narratives are dropped everywhere. Structure stays for troubleshooting."""
    def scrub(res: dict) -> dict:
        res = {k: v for k, v in res.items() if k != "text"}
        if res.get("resourceType") in ("Patient", "Person", "RelatedPerson", "Practitioner"):
            res = {k: v for k, v in res.items() if k not in IDENTITY_KEYS}
            res["identifier"] = [i for i in res.get("identifier", []) if i.get("system") == PSEUDO_SYSTEM]
            res["extension"] = [e for e in res.get("extension", []) if str(e.get("url", "")).startswith("urn:smartct:")]
            res.pop("id", None)
            res.setdefault("meta", {})["security"] = [SECURITY_PSEUDED]
        return res

    out = copy.deepcopy(payload) if isinstance(payload, dict) else {}
    if out.get("resourceType") == "Bundle":
        out.pop("text", None)
        out["entry"] = [{**e, "resource": scrub(e["resource"])} if isinstance(e, dict) and isinstance(e.get("resource"), dict)
                        else e for e in out.get("entry", [])]
        return out
    return scrub(out)


def parse_referral_bundle(bundle: dict, *, on: date | None = None) -> dict:
    """Extract the fields needed to create a transfer from a referral transaction Bundle.

    Direct identifiers (names, birth date, address, MRN/SSN…) are never read; an age band is derived from the
    birth date (on ``on``, the service day) when the sender does not send one."""
    res = {e["resource"]["resourceType"]: e["resource"] for e in bundle.get("entry", []) if "resource" in e}
    obs = [e["resource"] for e in bundle.get("entry", []) if e.get("resource", {}).get("resourceType") == "Observation"]
    pat, sr, task = res.get("Patient"), res.get("ServiceRequest"), res.get("Task")
    if not pat or not sr:
        raise ValueError("referral Bundle must contain a Patient and a ServiceRequest")
    ext = {e.get("url"): e for e in pat.get("extension", [])}
    sr_ext = {e.get("url"): e for e in sr.get("extension", [])}
    coding = next((c for c in sr.get("code", {}).get("coding", []) if c.get("system") == PROTOCOL_SYSTEM), None)
    if coding is None or coding.get("code") not in C.PROTOCOLS:
        raise ValueError(f"ServiceRequest.code must use {PROTOCOL_SYSTEM} with one of {list(C.PROTOCOLS)}")
    ident = next((i.get("value") for i in pat.get("identifier", []) if i.get("system") == PSEUDO_SYSTEM), None)
    egfr = weight = None
    for o in obs:
        code = next((c.get("code") for c in o.get("code", {}).get("coding", [])), None)
        val = o.get("valueQuantity", {}).get("value")
        if code in EGFR_LOINC:
            egfr = val
        elif code == LOINC_WEIGHT:
            weight = val
    req = (task or sr).get("requester", {}).get("reference", "")
    band = ext.get(EXT_AGE_BAND, {}).get("valueString")
    if band is None and pat.get("birthDate"):
        band = age_band_from_birth_date(str(pat["birthDate"]), on or date.today())
    return {
        "pseudo_id": ident,
        "sex": SEX_FROM_GENDER.get(pat.get("gender"), "U"),
        "age_band": band or "50-59",
        "mobility": ext.get(EXT_MOBILITY, {}).get("valueCode", "stretcher"),
        "isolation": bool(ext.get(EXT_ISOLATION, {}).get("valueBoolean", False)),
        "iv_in_situ": bool(ext.get(EXT_IV, {}).get("valueBoolean", False)),
        "protocol": coding["code"],
        "contrast": bool(sr_ext.get(EXT_CONTRAST, {}).get("valueBoolean", C.PROTOCOLS[coding["code"]]["contrast_policy"] == "always")),
        "urgency": "urgent" if sr.get("priority") in ("urgent", "stat", "asap") else "semi_urgent",
        "clinical_summary": next((r.get("text") for r in sr.get("reasonCode", [])), None),
        "egfr": egfr, "weight_kg": weight,
        "referring_code": req.split("/", 1)[1] if req.startswith("Organization/") else None,
    }
