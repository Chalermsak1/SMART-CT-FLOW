"""Referral measures: exact arithmetic on a hand-built day, missing-on-arrival by happened times, an empty day, and a
response with counts and minutes only (no patient)."""

from __future__ import annotations

from app.services.referral_measures import EmergencyRow, FactRow, Rows, TransferRow, compute
from app.tests.conftest import seed


def _day() -> Rows:
    return Rows(
        transfers=[
            # patient, requested, accepted, arrived, room in
            TransferRow(1, 600.0, 610.0, 650.0, 670.0),
            TransferRow(2, 620.0, 630.0, 680.0, 690.0),
            TransferRow(3, 700.0, 705.0, None, None),  # still on the road
        ],
        emergencies=[EmergencyRow(10, prealert=640.0, door=655.0, door_to_ct=18.0, forced_room=True)],
        facts=[
            FactRow(1, "weight", recorded=640.0, status="reported"),  # known before patient 1 arrived (650)
            FactRow(2, "weight", recorded=681.0, status="checked"),  # entered a minute after patient 2 arrived (680)
            FactRow(1, "egfr", recorded=650.0, status="differs"),  # at the arrival minute counts as known
            FactRow(10, "outside_imaging", recorded=650.0, status="reported", decision="repeat", reason="images not readable"),
            FactRow(2, "outside_imaging", recorded=670.0, status="checked", decision="use"),
        ],
        plans_rejected=2,
    )


def test_exact_medians_on_a_hand_built_day():
    out = compute(_day())
    assert out["acceptance_to_arrival"] == {"n": 2, "median_min": 45.0, "p90_min": 49.0}
    assert out["notice_before_arrival"]["transfers"] == {"n": 2, "median_min": 55.0, "p90_min": 59.0}
    assert out["notice_before_arrival"]["prealerts"] == {"n": 1, "median_min": 15.0, "p90_min": 15.0}
    assert out["door_to_ct"]["transfers"] == {"n": 2, "median_min": 15.0, "p90_min": 19.0}
    assert out["door_to_ct"]["emergencies"]["median_min"] == 18.0
    assert out["reported_then_differed"] == 1
    assert out["outside_imaging"] == {"use": 1, "repeat": 1, "repeat_reasons": ["images not readable"]}
    assert out["overrides"] == {"plans_rejected": 2, "emergency_forced_room": 1}


def test_a_fact_recorded_after_arrival_counts_as_missing_on_arrival():
    out = compute(_day())["missing_on_arrival"]
    assert out["arrived"] == 3  # two transfers and one emergency
    assert out["by_key"]["weight"] == 2  # patient 2 (recorded after arrival) and patient 10 (never)
    assert out["by_key"]["egfr"] == 2  # patient 1 known at the arrival minute; 2 and 10 not
    assert out["by_key"]["iv_line"] == 3


def test_empty_day_returns_zero_counts_without_errors():
    out = compute(Rows())
    assert out["acceptance_to_arrival"] == {"n": 0, "median_min": None, "p90_min": None}
    assert out["missing_on_arrival"] == {"arrived": 0, "by_key": {k: 0 for k in out["missing_on_arrival"]["by_key"]}}
    assert out["outside_imaging"]["repeat_reasons"] == []


def test_endpoint_counts_todays_referrals_without_patient_identifiers(api, engine):
    seed()
    before = api("radiologist", "GET", "analytics/referral-measures")
    assert before.status_code == 200, before.text
    r = api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": "brain", "contrast": False,
                                                         "urgency": "urgent"})
    tid = r.json()["id"]
    assert api("coordinator.b", "POST", f"transfers/{tid}/accept", json={"accepting_physician": "Dr. Test (synthetic)"}).status_code == 200
    assert api("coordinator.b", "POST", f"transfers/{tid}/arrived").status_code == 200
    after = api("radiologist", "GET", "analytics/referral-measures").json()
    assert after["acceptance_to_arrival"]["n"] == before.json()["acceptance_to_arrival"]["n"] + 1
    assert after["missing_on_arrival"]["arrived"] == before.json()["missing_on_arrival"]["arrived"] + 1
    text = str(after)
    pseudo = api("radiologist", "GET", f"cases/transfer/{tid}").json()["pseudo_id"]
    assert pseudo not in text and "TR-" not in text and "SYN-" not in text
    assert api("nurse", "GET", "analytics/referral-measures").status_code == 403
