"""FHIR interoperability check against independent open-source tools.

Outbound: every FHIR resource this API produces is checked by HAPI FHIR's R4 validator ($validate).
Inbound:  Synthea-generated R4 patients (names, birth dates, addresses, SSN/MRN identifiers, US Core extensions
          and lab Observations, as a real HIS would send) are wrapped in referral transaction Bundles and posted
          to this API. The check verifies that each referral creates a transfer, that age band, weight and eGFR
          are mapped, and that no direct identifier is echoed back by the API.

All data is synthetic (Synthea). Run HAPI locally (docker run -p 18090:8080 hapiproject/hapi:latest) so nothing
is sent to a public server.

    python scripts/fhir_interop_check.py --api http://localhost:18110 --hapi http://localhost:18090/fhir \\
        --synthea .cache/datasets/synthea/output/fhir --patients 8
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from collections import Counter
from datetime import date
from pathlib import Path

import httpx

EGFR_LOINC = {"98979-8", "62238-1", "33914-3", "48642-3", "48643-1"}
WEIGHT_LOINC = "29463-7"
PROTOCOL_SYSTEM = "urn:smartct:protocol"
FHIR_JSON = {"content-type": "application/fhir+json", "accept": "application/fhir+json"}


def login(http: httpx.Client, api: str, user: str, password: str) -> dict:
    r = http.post(f"{api}/api/v1/auth/login", json={"username": user, "password": password})
    r.raise_for_status()
    return {"authorization": f"Bearer {r.json()['access_token']}"}


def hapi_validate(http: httpx.Client, hapi: str, resource: dict) -> list[dict]:
    r = http.post(f"{hapi}/{resource['resourceType']}/$validate", json=resource, headers=FHIR_JSON)
    if r.status_code not in (200, 412, 422):
        raise RuntimeError(f"HAPI $validate returned {r.status_code}: {r.text[:200]}")
    oo = r.json()
    return [i for i in oo.get("issue", []) if i.get("severity") in ("fatal", "error", "warning")]


def _issue_key(rt: str, i: dict) -> str:
    msg = re.sub(r"\b[0-9a-f]{8,}\b|px-[a-z0-9]+|tr-\d+|sr-[a-z0-9-]+|\d{4}-\d\d-\d\dT[\d:.+-]+", "…", i.get("diagnostics", ""))
    return f"{i['severity']:<7} {rt}: {msg[:220]}"


def outbound(http: httpx.Client, api: str, hapi: str, staff: dict, limit: int) -> tuple[int, Counter]:
    resources: list[dict] = [http.get(f"{api}/fhir/r4/metadata").json()]
    rows = http.get(f"{api}/api/v1/transfers", params={"limit": limit}, headers=staff).json()["items"]
    for t in rows:
        resources += http.get(f"{api}/api/v1/transfers/{t['id']}/fhir", headers=staff).json()["resources"]
    audit = http.get(f"{api}/fhir/r4/AuditEvent", params={"_count": 5}, headers=staff).json()
    resources += [e["resource"] for e in audit.get("entry", [])]
    issues: Counter = Counter()
    for res in resources:
        for i in hapi_validate(http, hapi, res):
            issues[_issue_key(res["resourceType"], i)] += 1
    return len(resources), issues


def all_transfers(http: httpx.Client, api: str, headers: dict) -> list[dict]:
    out: list[dict] = []
    while True:
        r = http.get(f"{api}/api/v1/transfers", params={"limit": 100, "offset": len(out)}, headers=headers)
        r.raise_for_status()
        page = r.json()
        out += page["items"]
        if not page["items"] or len(out) >= page["total"]:
            return out


def _latest(entries: list[dict], codes: set[str], subject: str) -> dict | None:
    obs = [e["resource"] for e in entries if e["resource"]["resourceType"] == "Observation"
           and any(c.get("code") in codes for c in e["resource"].get("code", {}).get("coding", []))
           and "valueQuantity" in e["resource"]]
    obs.sort(key=lambda o: o.get("effectiveDateTime", ""))
    if not obs:
        return None
    o = json.loads(json.dumps(obs[-1]))
    o.pop("encounter", None)  # the encounter is not part of the referral
    o["subject"] = {"reference": subject}
    return o


def referral_from_synthea(path: Path, protocol: str, referring: str) -> tuple[dict, dict]:
    """A referral transaction Bundle around an unmodified Synthea Patient, plus the identifiers to look for."""
    src = json.loads(path.read_text())
    entries = src["entry"]
    patient = next(e["resource"] for e in entries if e["resource"]["resourceType"] == "Patient")
    pat_url = f"urn:uuid:{patient['id']}"
    obs = [o for o in (_latest(entries, {WEIGHT_LOINC}, pat_url), _latest(entries, EGFR_LOINC, pat_url)) if o]
    sr_url = f"urn:uuid:{uuid.uuid4()}"
    sr = {"resourceType": "ServiceRequest", "status": "active", "intent": "order", "priority": "urgent",
          "code": {"coding": [{"system": PROTOCOL_SYSTEM, "code": protocol}]},
          "subject": {"reference": pat_url}, "requester": {"reference": f"Organization/{referring}"},
          "reasonCode": [{"text": "Interoperability test referral (Synthea synthetic patient)"}]}
    bundle = {"resourceType": "Bundle", "type": "transaction", "entry": [
        {"fullUrl": pat_url, "resource": patient, "request": {"method": "POST", "url": "Patient"}},
        {"fullUrl": sr_url, "resource": sr, "request": {"method": "POST", "url": "ServiceRequest"}},
        *({"fullUrl": f"urn:uuid:{o['id']}", "resource": o, "request": {"method": "POST", "url": "Observation"}} for o in obs)]}
    names = [n for nm in patient.get("name", []) for n in (nm.get("family"), *nm.get("given", [])) if n]
    secrets = {"name": names, "birthDate": [patient.get("birthDate")],
               "address": [ln for a in patient.get("address", []) for ln in a.get("line", [])],
               "identifier": [i["value"] for i in patient.get("identifier", []) if i.get("value")],
               "telecom": [t["value"] for t in patient.get("telecom", []) if t.get("value")]}
    expect = {"birthDate": patient.get("birthDate"), "gender": patient.get("gender"),
              "weight": next((o["valueQuantity"]["value"] for o in obs if o["code"]["coding"][0]["code"] == WEIGHT_LOINC), None),
              "egfr": next((o["valueQuantity"]["value"] for o in obs if any(c["code"] in EGFR_LOINC for c in o["code"]["coding"])), None),
              "secrets": {k: [str(v) for v in vs if v] for k, vs in secrets.items()}}
    return bundle, expect


def age_band(birth: str, on: date) -> str:
    b = date.fromisoformat(birth)
    age = on.year - b.year - ((on.month, on.day) < (b.month, b.day))
    for lo, band in ((80, "80+"), (70, "70-79"), (60, "60-69"), (50, "50-59"), (40, "40-49"), (30, "30-39")):
        if age >= lo:
            return band
    return "18-29"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default="http://localhost:18110")
    ap.add_argument("--hapi", default="http://localhost:18090/fhir")
    ap.add_argument("--synthea", type=Path, required=True, help="Synthea output/fhir directory")
    ap.add_argument("--patients", type=int, default=8)
    ap.add_argument("--transfers", type=int, default=6, help="transfers whose resources are validated outbound")
    ap.add_argument("--password", default=os.environ.get("SMARTCT_DEMO_PASSWORD", "SmartCT-demo-2026"))
    args = ap.parse_args()
    api, hapi = args.api.rstrip("/"), args.hapi.rstrip("/")
    failures: list[str] = []
    with httpx.Client(timeout=60) as http:
        meta = http.get(f"{hapi}/metadata", headers=FHIR_JSON).json()
        print(f"HAPI FHIR {meta.get('software', {}).get('version', '?')} (FHIR {meta.get('fhirVersion')}) at {hapi}")
        staff = login(http, api, "radiologist", args.password)
        coord = login(http, api, "coordinator.a", args.password)

        n, issues = outbound(http, api, hapi, staff, args.transfers)
        errors = sum(c for k, c in issues.items() if not k.startswith("warning"))
        print(f"\nOutbound: {n} resources from this API validated by HAPI — "
              f"{errors} error(s), {sum(issues.values()) - errors} warning(s)")
        for k, c in issues.most_common():
            print(f"  {c:>3}× {k}")
        if errors:
            failures.append(f"outbound: {errors} HAPI validation error(s)")

        files = sorted(p for p in args.synthea.glob("*.json")
                       if not p.name.startswith(("hospitalInformation", "practitionerInformation")))[: args.patients]
        if not files:
            failures.append(f"no Synthea patient bundles in {args.synthea}")
        sim_day = date.fromisoformat(http.get(f"{api}/api/v1/simulation/state", headers=staff).json()
                                     .get("service_day", date.today().isoformat()))
        print(f"\nInbound: {len(files)} Synthea patients as referral Bundles (simulated day {sim_day})")
        protocols = ["cta", "abdomen", "chest", "brain"]
        for k, path in enumerate(files):
            bundle, expect = referral_from_synthea(path, protocols[k % 4], "HOSP-A")
            raw = [i for i in hapi_validate(http, hapi, bundle) if i["severity"] in ("error", "fatal")]
            unchecked = [i for i in raw if "not fetch unknown profiles" in i.get("diagnostics", "")]
            in_issues = [i for i in raw if i not in unchecked]  # US Core etc. are not installed on a stock HAPI
            r = http.post(f"{api}/fhir/r4", json=bundle, headers={**coord, **FHIR_JSON})
            if r.status_code != 200:
                failures.append(f"{path.name}: {r.status_code} {r.text[:200]}")
                print(f"  FAIL {path.name}: HTTP {r.status_code} {r.text[:160]}")
                continue
            task_id = r.json()["entry"][0]["response"]["location"].split("/", 1)[1]
            tr = next(t for t in all_transfers(http, api, staff) if t.get("fhir_task_id") == task_id)
            detail = http.get(f"{api}/api/v1/transfers/{tr['id']}", headers=staff).json()
            fhir = http.get(f"{api}/api/v1/transfers/{tr['id']}/fhir", headers=staff).json()
            pat = next(x for x in fhir["resources"] if x["resourceType"] == "Patient")
            echoed = json.dumps([detail, fhir])
            leaks = [f"{kind}={v!r}" for kind, vs in expect["secrets"].items() for v in vs
                     if len(v) >= 4 and v in echoed]
            got_band = next((e.get("valueString") for e in pat.get("extension", []) if e["url"].endswith("age-band")), None)
            want_band = age_band(expect["birthDate"], sim_day) if expect["birthDate"] else None
            obs = {o["code"]["coding"][0]["code"]: o.get("valueQuantity", {}).get("value")
                   for o in fhir["resources"] if o["resourceType"] == "Observation"}
            checks = {
                "input is valid FHIR R4": not in_issues,
                "no identifiers echoed": not leaks,
                f"age band {want_band}": got_band == want_band,
                "weight mapped": expect["weight"] is None or obs.get(WEIGHT_LOINC) == round(float(expect["weight"]), 1),
                "eGFR mapped": expect["egfr"] is None or any(c in obs for c in EGFR_LOINC),
            }
            bad = [c for c, ok in checks.items() if not ok]
            status = "PASS" if not bad else "FAIL"
            print(f"  {status} {path.name[:42]:<42} -> {tr['code']} {pat['identifier'][0]['value']}  "
                  f"band {got_band}  weight {obs.get(WEIGHT_LOINC)}  eGFR {next((obs[c] for c in obs if c in EGFR_LOINC), None)}"
                  f"  (HAPI on input: {len(in_issues)} R4 error(s), {len(unchecked)} profile(s) not installed)"
                  + (f"  ✗ {', '.join(bad)}" if bad else ""))
            if leaks:
                print(f"       leaked: {leaks[:4]}")
            failures += [f"{path.name}: {c}" for c in bad]
    print()
    if failures:
        print("FAILED:\n  " + "\n  ".join(failures))
        return 1
    print("ALL CHECKS PASSED (synthetic data; HAPI validation is structural/profile conformance, not certification)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
