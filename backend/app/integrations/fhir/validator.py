"""Lightweight structural validation for the FHIR R4 resources this prototype exchanges.

Checks required elements, R4 required value-set bindings (status / intent / gender…),
primitive formats (id, dateTime, instant), reference syntax and Bundle structure.
It is NOT a full FHIR validator (no StructureDefinition/terminology server); results
are reported as an R4 ``OperationOutcome``.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

ID_RE = re.compile(r"^[A-Za-z0-9\-\.]{1,64}$")
DATETIME_RE = re.compile(
    r"^([0-9]([0-9]([0-9][1-9]|[1-9]0)|[1-9]00)|[1-9]000)(-(0[1-9]|1[0-2])(-(0[1-9]|[1-2][0-9]|3[0-1])"
    r"(T([01][0-9]|2[0-3]):[0-5][0-9]:([0-5][0-9]|60)(\.[0-9]+)?(Z|(\+|-)((0[0-9]|1[0-3]):[0-5][0-9]|14:00)))?)?)?$")
INSTANT_RE = re.compile(
    r"^([0-9]([0-9]([0-9][1-9]|[1-9]0)|[1-9]00)|[1-9]000)-(0[1-9]|1[0-2])-(0[1-9]|[1-2][0-9]|3[0-1])"
    r"T([01][0-9]|2[0-3]):[0-5][0-9]:([0-5][0-9]|60)(\.[0-9]+)?(Z|(\+|-)((0[0-9]|1[0-3]):[0-5][0-9]|14:00))$")
REF_RE = re.compile(r"^(([A-Z][A-Za-z]+/[A-Za-z0-9\-\.]{1,64})|(urn:uuid:[0-9a-fA-F\-]{36})|(https?://\S+))$")

VALUESETS = {
    ("Patient", "gender"): {"male", "female", "other", "unknown"},
    ("ServiceRequest", "status"): {"draft", "active", "on-hold", "revoked", "completed", "entered-in-error", "unknown"},
    ("ServiceRequest", "intent"): {"proposal", "plan", "directive", "order", "original-order", "reflex-order",
                                   "filler-order", "instance-order", "option"},
    ("ServiceRequest", "priority"): {"routine", "urgent", "asap", "stat"},
    ("Task", "status"): {"draft", "requested", "received", "accepted", "rejected", "ready", "cancelled", "in-progress",
                         "on-hold", "failed", "completed", "entered-in-error"},
    ("Task", "intent"): {"unknown", "proposal", "plan", "order", "original-order", "reflex-order", "filler-order",
                         "instance-order", "option"},
    ("Task", "priority"): {"routine", "urgent", "asap", "stat"},
    ("Encounter", "status"): {"planned", "arrived", "triaged", "in-progress", "onleave", "finished", "cancelled",
                              "entered-in-error", "unknown"},
    ("Observation", "status"): {"registered", "preliminary", "final", "amended", "corrected", "cancelled",
                                "entered-in-error", "unknown"},
    ("AuditEvent", "action"): {"C", "R", "U", "D", "E"},
    ("AuditEvent", "outcome"): {"0", "4", "8", "12"},
    ("Bundle", "type"): {"document", "message", "transaction", "transaction-response", "batch", "batch-response",
                         "history", "searchset", "collection"},
}
REQUIRED = {
    "Patient": [],
    "ServiceRequest": ["status", "intent", "subject"],
    "Task": ["status", "intent"],
    "Encounter": ["status", "class"],
    "Observation": ["status", "code"],
    "AuditEvent": ["type", "recorded", "agent", "source"],
    "Bundle": ["type"],
    "Organization": [],
}
SUPPORTED = set(REQUIRED)


class Issues:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def error(self, path: str, msg: str, code: str = "invalid") -> None:
        self.items.append({"severity": "error", "code": code, "diagnostics": msg, "expression": [path]})

    def warn(self, path: str, msg: str) -> None:
        self.items.append({"severity": "warning", "code": "informational", "diagnostics": msg, "expression": [path]})

    @property
    def ok(self) -> bool:
        return not any(i["severity"] == "error" for i in self.items)


def _reference(ref: Any, path: str, issues: Issues) -> None:
    if not isinstance(ref, dict):
        issues.error(path, "Reference must be an object", "structure")
        return
    r = ref.get("reference")
    if r is None and "display" not in ref and "identifier" not in ref:
        issues.error(path, "Reference needs reference, identifier or display", "required")
    elif r is not None and (not isinstance(r, str) or not REF_RE.match(r)):
        issues.error(f"{path}.reference", f"invalid reference '{r}'", "value")


def _codeable(cc: Any, path: str, issues: Issues) -> None:
    if not isinstance(cc, dict):
        issues.error(path, "CodeableConcept must be an object", "structure")
        return
    codings = cc.get("coding", [])
    if not isinstance(codings, list):
        issues.error(f"{path}.coding", "coding must be an array", "structure")
        return
    if not codings and not cc.get("text"):
        issues.error(path, "CodeableConcept needs coding or text", "required")
    for i, c in enumerate(codings):
        if not isinstance(c, dict) or not c.get("code") or not c.get("system"):
            issues.error(f"{path}.coding[{i}]", "Coding needs system and code", "required")


def _instant(value: Any) -> datetime | None:
    """A full date-time with a time zone, else None (partial dates are not comparable)."""
    if not isinstance(value, str) or "T" not in value:
        return None
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else None


def validate_resource(res: Any, path: str | None = None, issues: Issues | None = None) -> Issues:
    issues = issues or Issues()
    if not isinstance(res, dict):
        issues.error(path or "$", "resource must be a JSON object", "structure")
        return issues
    rt = res.get("resourceType")
    path = path or rt or "$"
    if rt not in SUPPORTED:
        issues.error(f"{path}.resourceType", f"unsupported or missing resourceType '{rt}'", "not-supported")
        return issues
    if "id" in res and (not isinstance(res["id"], str) or not ID_RE.match(res["id"])):
        issues.error(f"{path}.id", f"invalid id '{res.get('id')}'", "value")
    for field in REQUIRED[rt]:
        if field not in res or res[field] in (None, "", []):
            issues.error(f"{path}.{field}", f"{rt}.{field} is required (min=1)", "required")
    for (vrt, field), allowed in VALUESETS.items():
        if vrt == rt and field in res and res[field] not in allowed:
            issues.error(f"{path}.{field}", f"'{res[field]}' is not in the required value set for {rt}.{field}", "code-invalid")
    for k in ("authoredOn", "effectiveDateTime", "lastModified"):
        if k in res and (not isinstance(res[k], str) or not DATETIME_RE.match(res[k])):
            issues.error(f"{path}.{k}", f"invalid dateTime '{res.get(k)}'", "value")
    if rt == "Task":
        authored, modified = _instant(res.get("authoredOn")), _instant(res.get("lastModified"))
        if authored and modified and modified < authored:
            issues.error(f"{path}.lastModified", "inv-1: lastModified must be greater than or equal to authoredOn",
                         "invariant")
    if rt == "AuditEvent" and "recorded" in res and not (isinstance(res["recorded"], str) and INSTANT_RE.match(res["recorded"])):
        issues.error(f"{path}.recorded", "recorded must be an instant", "value")
    if rt == "Patient":
        for i, ident in enumerate(res.get("identifier", [])):
            if not isinstance(ident, dict) or not ident.get("value"):
                issues.error(f"{path}.identifier[{i}]", "identifier.value required", "required")
        if "name" in res:
            issues.warn(f"{path}.name", "names are not accepted by this pseudonymised prototype and were ignored")
    if rt in ("ServiceRequest", "Task", "Encounter", "Observation"):
        for k in ("subject", "for", "focus", "requester", "owner", "serviceProvider"):
            if k in res:
                _reference(res[k], f"{path}.{k}", issues)
        for i, perf in enumerate(res.get("performer", []) if isinstance(res.get("performer"), list) else []):
            _reference(perf, f"{path}.performer[{i}]", issues)
    if rt == "ServiceRequest" and "code" in res:
        _codeable(res["code"], f"{path}.code", issues)
    if rt == "Observation":
        if "code" in res:
            _codeable(res["code"], f"{path}.code", issues)
        vq = res.get("valueQuantity")
        if vq is not None and not isinstance(vq.get("value") if isinstance(vq, dict) else None, (int, float)):
            issues.error(f"{path}.valueQuantity.value", "valueQuantity.value must be a number", "value")
    if rt == "Encounter" and "class" in res:
        c = res["class"]
        if not isinstance(c, dict) or not c.get("system") or not c.get("code"):
            issues.error(f"{path}.class", "Encounter.class must be a Coding with system and code", "value")
    if rt == "AuditEvent":
        if not isinstance(res.get("type"), dict) or not res["type"].get("code"):
            issues.error(f"{path}.type", "AuditEvent.type must be a Coding", "value")
        for i, ag in enumerate(res.get("agent", []) if isinstance(res.get("agent"), list) else []):
            if not isinstance(ag, dict) or not isinstance(ag.get("requestor"), bool):
                issues.error(f"{path}.agent[{i}].requestor", "agent.requestor (boolean) is required", "required")
        src = res.get("source")
        if isinstance(src, dict) and "observer" not in src:
            issues.error(f"{path}.source.observer", "source.observer is required", "required")
    if rt == "Bundle":
        entries = res.get("entry", [])
        if not isinstance(entries, list):
            issues.error(f"{path}.entry", "entry must be an array", "structure")
            entries = []
        for i, ent in enumerate(entries):
            ep = f"{path}.entry[{i}]"
            if not isinstance(ent, dict) or "resource" not in ent:
                issues.error(ep, "entry.resource is required", "required")
                continue
            if res.get("type") in ("transaction", "batch"):
                req = ent.get("request")
                if not isinstance(req, dict) or req.get("method") not in ("GET", "HEAD", "POST", "PUT", "DELETE", "PATCH") \
                        or not req.get("url"):
                    issues.error(f"{ep}.request", "transaction entries need request.method and request.url", "required")
            validate_resource(ent["resource"], f"{ep}.resource", issues)
    return issues


def operation_outcome(issues: Issues) -> dict:
    items = issues.items or [{"severity": "information", "code": "informational",
                              "diagnostics": "No issues detected (structural validation only)"}]
    return {"resourceType": "OperationOutcome", "issue": items}
