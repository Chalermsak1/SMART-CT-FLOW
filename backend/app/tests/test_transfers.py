"""Two-hospital transfer workflow and Referral P0 safety controls:
- Receiving-hospital-only acceptance with a mandatory deciding physician name
- No automatic clinical priority assignment
- Manual arrival, manual ETA update and cancellation (with active-scan protection)
- Separate happened_at and recorded_at timestamps on every milestone
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import ExaminationOrder, QueueEntry, SchedulePlan


def test_transfer_lifecycle(day, api):
    r = api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": "cta", "contrast": True,
                                                         "urgency": "urgent", "departure_in_min": 2,
                                                         "clinical_summary": "synthetic referral"})
    assert r.status_code == 201, r.text
    tr = r.json()
    assert tr["status"] == "requested" and tr["referring"]["code"] == "HOSP-A"
    assert tr["priority"] == 3  # never auto-escalated before clinical review
    acc = api("coordinator.b", "POST", f"transfers/{tr['id']}/accept",
              json={"accepting_physician": "Dr. Somchai (Neurology)", "channel": "phone"})
    assert acc.status_code == 200, acc.text
    assert acc.json()["status"] == "accepted"
    assert acc.json()["accepting_physician"] == "Dr. Somchai (Neurology)"
    assert acc.json()["proposed_plan"]["kind"] == "transfer"  # slot reservation is a proposal, needs approval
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
    acc = api("coordinator.b", "POST", f"transfers/{tr['id']}/accept",
              json={"accepting_physician": "Dr. Prawit (Radiology)"}).json()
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


def test_only_receiving_hospital_staff_may_accept_and_must_name_deciding_physician(day, api):
    """Referral P0 #1: only receiving-hospital staff may record acceptance, and must specify the deciding physician."""
    tr = api("coordinator.a", "POST", "transfers", json={
        "referring_code": "HOSP-A", "protocol": "brain", "contrast": False, "urgency": "urgent",
    }).json()

    # Referring hospital coordinator cannot accept even with a physician name.
    r_ref = api("coordinator.a", "POST", f"transfers/{tr['id']}/accept",
                json={"accepting_physician": "Dr. Referring"})
    assert r_ref.status_code == 403

    # Unauthorised receiving-hospital roles cannot accept.
    for role in ("nurse", "analyst", "radtech"):
        assert api(role, "POST", f"transfers/{tr['id']}/accept",
                   json={"accepting_physician": "Dr. Somchai"}).status_code == 403, role

    # Receiving coordinator cannot accept without a deciding physician name or with whitespace only.
    assert api("coordinator.b", "POST", f"transfers/{tr['id']}/accept").status_code == 422
    assert api("coordinator.b", "POST", f"transfers/{tr['id']}/accept", json={}).status_code == 422
    assert api("coordinator.b", "POST", f"transfers/{tr['id']}/accept",
               json={"accepting_physician": "   "}).status_code == 422

    # Valid acceptance by receiving coordinator records the deciding physician and channel in transfer & audit trail.
    ok = api("coordinator.b", "POST", f"transfers/{tr['id']}/accept",
             json={"accepting_physician": "  Dr. Aranya (Neurosurgery)  ", "channel": "teleconsult"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["status"] == "accepted"
    assert body["accepting_physician"] == "Dr. Aranya (Neurosurgery)"
    assert body["acceptance_channel"] == "teleconsult"

    audits = api("admin", "GET", "audit?action=transfer.accept").json()["items"]
    match = next(a for a in audits if a["entity_id"] == str(tr["id"]))
    assert match["detail"]["accepting_physician"] == "Dr. Aranya (Neurosurgery)"
    assert match["username"] == "coordinator.b"


def test_clinical_priority_is_never_assigned_automatically(day, api, db):
    """Referral P0 #2: creating/accepting an urgent referral or ICU/TRANSFER exam never auto-elevates clinical priority."""
    tr = api("coordinator.a", "POST", "transfers", json={
        "referring_code": "HOSP-A", "protocol": "cta", "contrast": True, "urgency": "urgent",
    }).json()
    db.expire_all()
    ex = db.get(ExaminationOrder, tr["exam_id"])
    assert ex.priority == 3
    assert ex.priority_set_by is None and ex.priority_reason is None

    # Accepting the referral still does not auto-assign clinical priority.
    acc = api("radiologist", "POST", f"transfers/{tr['id']}/accept",
              json={"accepting_physician": "Dr. Radiologist"}).json()
    assert acc["priority"] == 3
    db.expire_all()
    ex = db.get(ExaminationOrder, tr["exam_id"])
    assert ex.priority == 3 and ex.priority_set_by is None

    # Creating a new ICU patient + examination via /patients & /examinations also starts at routine priority 3.
    pat = api("er.staff", "POST", "patients", json={"category": "ICU", "mobility": "icu"}).json()
    created_ex = api("er.staff", "POST", "examinations", json={"patient_id": pat["id"], "protocol": "chest"}).json()
    assert created_ex["priority"] == 3
    assert created_ex["priority_reason"] is None

    # Only authorised clinical staff (Perm.SET_PRIORITY) can elevate priority with an explicit reason.
    up = api("radiologist", "PUT", f"examinations/{ex.id}/priority",
             json={"priority": 2, "reason": "Confirmed acute dissection suspicion on tele-consult"})
    assert up.status_code == 200 and up.json()["priority"] == 2


def test_transfer_manual_eta_manual_arrival_and_cancel(day, api, db):
    """Referral P0 #3: Manual Arrival, ETA Update and Cancel (with slot release and active-scan protection)."""
    now0 = api("radtech", "GET", "queue/snapshot").json()["clock"]["minute"]
    tr = api("coordinator.a", "POST", "transfers", json={
        "referring_code": "HOSP-A", "protocol": "brain", "contrast": False, "urgency": "urgent", "departure_in_min": 30,
    }).json()
    acc = api("coordinator.b", "POST", f"transfers/{tr['id']}/accept",
              json={"accepting_physician": "Dr. Somchai"}).json()
    first_plan_id = acc["proposed_plan"]["id"]

    # Manual ETA update refreshes expected arrival and re-proposes the open transfer schedule plan.
    eta_res = api("coordinator.b", "POST", f"transfers/{tr['id']}/eta",
                  json={"eta_min": 45, "note": "Crew phoned from highway"})
    assert eta_res.status_code == 200, eta_res.text
    updated = eta_res.json()
    assert updated["eta"] == pytest.approx(now0 + 45, abs=0.5)
    assert updated["manual_eta_note"] == "Crew phoned from highway"
    assert updated["proposed_plan"]["id"] != first_plan_id
    db.expire_all()
    assert db.get(SchedulePlan, first_plan_id).status == "expired"

    # Referring hospital coordinator cannot mark arrival at Hospital B.
    assert api("coordinator.a", "POST", f"transfers/{tr['id']}/arrived").status_code == 403

    # Receiving hospital staff manually record arrival directly (even if referring hospital never clicked depart).
    arr = api("coordinator.b", "POST", f"transfers/{tr['id']}/arrived", json={"note": "Arrived at ER bay 2"})
    assert arr.status_code == 200, arr.text
    assert arr.json()["status"] == "arrived" and arr.json()["arrived"] == pytest.approx(now0, abs=0.1)
    db.expire_all()
    assert db.get(ExaminationOrder, tr["exam_id"]).status == "arrived"
    # Duplicate arrival or ETA updates after arrival are rejected with 409.
    assert api("coordinator.b", "POST", f"transfers/{tr['id']}/arrived").status_code == 409
    assert api("coordinator.b", "POST", f"transfers/{tr['id']}/eta", json={"eta_min": 10}).status_code == 409

    # Cancel flow: requires a reason, cancels exam, removes queue entry and expires open transfer proposals.
    tr2 = api("coordinator.a", "POST", "transfers", json={
        "referring_code": "HOSP-A", "protocol": "chest", "contrast": False, "urgency": "semi_urgent",
    }).json()
    acc2 = api("coordinator.b", "POST", f"transfers/{tr2['id']}/accept",
               json={"accepting_physician": "Dr. Prawit"}).json()
    plan2_id = acc2["proposed_plan"]["id"]
    act = api("radtech", "GET", "scheduler/plans/active").json()["version"]
    assert api("radiologist", "POST", f"scheduler/plans/{plan2_id}/approve",
               json={"expected_active_version": act}).status_code == 200
    assert api("coordinator.a", "POST", f"transfers/{tr2['id']}/depart").status_code == 200

    assert api("coordinator.b", "POST", f"transfers/{tr2['id']}/cancel", json={"reason": "no"}).status_code == 422
    can = api("coordinator.b", "POST", f"transfers/{tr2['id']}/cancel",
              json={"reason": "Diverted to closer regional hospital"})
    assert can.status_code == 200, can.text
    assert can.json()["status"] == "cancelled"
    assert can.json()["cancel_reason"] == "Diverted to closer regional hospital"
    assert can.json()["buffer_reserved"] is False
    db.expire_all()
    assert db.get(ExaminationOrder, tr2["exam_id"]).status == "cancelled"
    q2 = db.scalars(select(QueueEntry).where(QueueEntry.exam_id == tr2["exam_id"])).first()
    assert q2 is not None and q2.status == "removed"
    assert api("coordinator.b", "POST", f"transfers/{tr2['id']}/cancel",
               json={"reason": "cancel again"}).status_code == 409


def test_happened_at_is_separated_from_recorded_at(day, api):
    """Referral P0 #4: happened_at and recorded_at are stored, validated and returned separately."""
    now = api("radtech", "GET", "queue/snapshot").json()["clock"]["minute"]

    # Future happened_at_minute (> current recorded clock) is rejected.
    future = api("coordinator.a", "POST", "transfers", json={
        "referring_code": "HOSP-A", "protocol": "brain", "contrast": False, "happened_at_minute": now + 15,
    })
    assert future.status_code == 422

    # Create referral whose phone request happened 25 min ago.
    req_hap = round(now - 25.0, 2)
    tr = api("coordinator.a", "POST", "transfers", json={
        "referring_code": "HOSP-A", "protocol": "brain", "contrast": False, "happened_at_minute": req_hap,
    })
    assert tr.status_code == 201, tr.text
    tr_data = tr.json()
    ts_req = tr_data["timestamps"]["requested"]
    assert ts_req["happened"] == pytest.approx(req_hap, abs=0.05)
    assert ts_req["recorded"] == pytest.approx(now, abs=0.05)
    assert ts_req["lag_min"] == pytest.approx(25.0, abs=0.1)

    # Physician accepted on the phone 18 min ago, recorded now.
    acc_hap = round(now - 18.0, 2)
    acc = api("coordinator.b", "POST", f"transfers/{tr_data['id']}/accept", json={
        "accepting_physician": "Dr. Somchai", "channel": "phone", "happened_at_minute": acc_hap,
    })
    assert acc.status_code == 200, acc.text
    ts_acc = acc.json()["timestamps"]["accepted"]
    assert ts_acc["happened"] == pytest.approx(acc_hap, abs=0.05)
    assert ts_acc["recorded"] == pytest.approx(now, abs=0.05)
    assert ts_acc["lag_min"] == pytest.approx(18.0, abs=0.1)

    # Ambulance departed 10 min ago, then advance clock 15 min and record arrival that happened 6 min before recording.
    dep_hap = round(now - 10.0, 2)
    assert api("coordinator.a", "POST", f"transfers/{tr_data['id']}/depart",
               json={"happened_at_minute": dep_hap}).status_code == 200
    api("admin", "POST", "simulation/advance", json={"minutes": 15})
    now2 = api("radtech", "GET", "queue/snapshot").json()["clock"]["minute"]
    # Arrival before departure is rejected.
    assert api("coordinator.b", "POST", f"transfers/{tr_data['id']}/arrived",
               json={"happened_at_minute": dep_hap - 5}).status_code == 422
    arr_hap = round(now2 - 6.0, 2)
    arr = api("coordinator.b", "POST", f"transfers/{tr_data['id']}/arrived",
              json={"happened_at_minute": arr_hap, "note": "ER nurse logbook time"})
    assert arr.status_code == 200, arr.text
    ts_arr = arr.json()["timestamps"]["arrived"]
    assert ts_arr["happened"] == pytest.approx(arr_hap, abs=0.05)
    assert ts_arr["recorded"] == pytest.approx(now2, abs=0.05)
    assert ts_arr["lag_min"] == pytest.approx(6.0, abs=0.1)

    # Operational events also preserve separate happened_at and recorded_at timestamps.
    evs = api("radtech", "GET", "events?category=transfer&limit=30").json()["items"]
    arr_ev = next(e for e in evs if e["kind"] == "transfer.arrived" and e["payload"].get("transfer_id") == tr_data["id"])
    assert arr_ev["happened_at"] != arr_ev["recorded_at"]
    assert arr_ev["entry_lag_min"] == pytest.approx(6.0, abs=0.1)
