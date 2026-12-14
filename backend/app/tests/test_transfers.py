"""Two-hospital transfer simulation: referral, acceptance, departure, simulated GPS, ETA updates, arrival."""

from __future__ import annotations


def test_transfer_lifecycle(day, api):
    r = api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": "cta", "contrast": True,
                                                         "urgency": "urgent", "departure_in_min": 2,
                                                         "clinical_summary": "synthetic referral"})
    assert r.status_code == 201, r.text
    tr = r.json()
    assert tr["status"] == "requested" and tr["referring"]["code"] == "HOSP-A"
    acc = api("coordinator.b", "POST", f"transfers/{tr['id']}/accept")
    assert acc.status_code == 200 and acc.json()["status"] == "accepted"
    assert acc.json()["proposed_plan"]["kind"] == "transfer"  # auto-buffer is a proposal, needs approval
    eta0 = api("radtech", "GET", f"transfers/{tr['id']}/eta").json()
    assert eta0["phase"] == "not_departed" and eta0["ct_ready_p50"] > eta0["arrival_p50"]
    api("coordinator.a", "POST", f"transfers/{tr['id']}/patient-ready")
    assert api("coordinator.a", "POST", f"transfers/{tr['id']}/depart").json()["status"] == "departed"
    api("admin", "POST", "simulation/advance", json={"minutes": 6})
    mid = api("radtech", "GET", f"transfers/{tr['id']}").json()
    assert 0 < mid["progress_km"] < mid["distance_km"]
    track = api("radtech", "GET", f"transfers/{tr['id']}/track").json()["events"]
    assert any(e["kind"] == "gps" for e in track)
    before = api("radtech", "GET", f"transfers/{tr['id']}/eta").json()["arrival_p50"]
    api("coordinator.a", "POST", f"transfers/{tr['id']}/traffic", json={"delay_min": 15})
    after = api("radtech", "GET", f"transfers/{tr['id']}/eta").json()["arrival_p50"]
    assert after >= before + 10
    notes = api("coordinator.b", "GET", "notifications?kind=transfer.eta_changed").json()["items"]
    assert any(n["transfer_id"] == tr["id"] for n in notes)
    api("admin", "POST", "simulation/advance", json={"minutes": 120})
    done = api("radtech", "GET", f"transfers/{tr['id']}").json()
    assert done["status"] in ("arrived", "ct_ready", "in_ct", "scanned"), done["status"]


def test_invalid_transfer_requests(day, api):
    assert api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-B", "protocol": "cta"}).status_code == 422
    assert api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": "pet"}).status_code == 422
    assert api("nurse", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": "brain"}).status_code == 403


def test_accepted_transfer_is_not_orphaned_when_its_proposal_expires(day, api):
    """Accepting a transfer creates a proposal; if a different plan is approved first, the transfer's exam must be
    covered by a fresh proposal instead of silently dropping out of every queue."""
    act = api("radtech", "GET", "scheduler/plans/active").json()["version"]
    other = api("radtech", "POST", "scheduler/optimize", json={"reason": "competing re-optimisation"}).json()
    tr = api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": "brain", "contrast": False,
                                                          "urgency": "urgent", "departure_in_min": 5}).json()
    acc = api("coordinator.b", "POST", f"transfers/{tr['id']}/accept").json()
    tr_plan = acc["proposed_plan"]
    assert tr_plan["based_on_version"] == act and other["based_on_version"] == act

    ok = api("radtech", "POST", f"scheduler/plans/{other['id']}/approve", json={"expected_active_version": act})
    assert ok.status_code == 200, ok.text
    assert api("radtech", "GET", f"scheduler/plans/{tr_plan['id']}").json()["status"] == "expired"
    exam_id = api("radtech", "GET", f"transfers/{tr['id']}").json()["exam_id"]
    queued = {q["exam_id"] for qs in api("radtech", "GET", "queue/snapshot").json()["queue"].values() for q in qs}
    pending = api("radtech", "GET", "queue/snapshot").json()["schedule"]["pending"]
    assert exam_id not in queued and pending, "orphaned transfer must be re-planned"
    cover = api("radtech", "GET", f"scheduler/plans/{pending[-1]['id']}").json()
    assert cover["based_on_version"] == act + 1 and exam_id in {a["exam_id"] for a in cover["assignments"]}
    ok2 = api("radiologist", "POST", f"scheduler/plans/{cover['id']}/approve", json={"expected_active_version": act + 1})
    assert ok2.status_code == 200, ok2.text
    queued = {q["exam_id"] for qs in api("radtech", "GET", "queue/snapshot").json()["queue"].values() for q in qs}
    assert exam_id in queued


def test_hospital_directory_lists_referring_and_receiving(day, api):
    r = api("coordinator.a", "GET", "transfers/hospitals")
    assert r.status_code == 200, r.text
    by_role = {}
    for h in r.json():
        by_role.setdefault(h["role"], []).append(h["code"])
    assert "HOSP-A" in by_role["referring"] and "HOSP-C" in by_role["referring"]
    assert by_role["receiving"] == ["HOSP-B"]
    assert api("analyst", "GET", "transfers/hospitals").status_code == 200  # directory only, no clinical data
