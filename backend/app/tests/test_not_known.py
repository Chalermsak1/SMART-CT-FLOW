"""'Not known' is a real answer: a patient registered without weight, allergy, IV or kidney answers stores None,
never a guessed 'No' or a default 70 kg, and nothing downstream (planner, prep tasks, worklist, FHIR) breaks on it."""

from __future__ import annotations

from app.core import catalog as C
from app.models import ExaminationOrder, Patient
from app.tests.conftest import seed


def _patient(api, **body):
    r = api("admin", "POST", "patients", json={"category": "OPD", **body})
    assert r.status_code == 201, r.text
    return r.json()


def test_patient_created_without_answers_stores_not_known(api, engine):
    seed()
    p = _patient(api)
    got = api("admin", "GET", f"patients/{p['id']}").json()
    assert got["weight_kg"] is None
    assert got["contrast_allergy"] is None
    assert got["iv_in_situ"] is None
    assert got["egfr_recent"] is None


def test_answers_that_are_given_are_kept(api, engine):
    seed()
    p = _patient(api, weight_kg=82.5, contrast_allergy=False, iv_in_situ=True, egfr_recent=True)
    assert (p["weight_kg"], p["contrast_allergy"], p["iv_in_situ"], p["egfr_recent"]) == (82.5, False, True, True)


def test_unknown_weight_never_crashes_the_planner(api, engine, db):
    seed()
    p = _patient(api)
    r = api("admin", "POST", "examinations", json={"patient_id": p["id"], "protocol": "chest", "contrast": True})
    assert r.status_code == 201, r.text
    exam_id = r.json()["id"]
    r = api("radtech", "POST", "scheduler/optimize", json={"reason": "unknown weight"})
    assert r.status_code == 201, r.text
    plan = api("radtech", "GET", f"scheduler/plans/{r.json()['id']}").json()
    assert any(a["exam_id"] == exam_id for a in plan["assignments"]), "exam with unknown weight must still be planned"


def test_unknown_iv_and_kidney_answers_still_create_the_prep_tasks(api, engine, db):
    seed()
    p = _patient(api)
    r = api("admin", "POST", "examinations", json={"patient_id": p["id"], "protocol": "chest", "contrast": True})
    assert r.status_code == 201, r.text
    ex = db.get(ExaminationOrder, r.json()["id"])
    kinds = {t.kind for t in ex.prep_tasks}
    assert {"iv_cannulation", "lab_egfr", "screening"} <= kinds


def test_planning_weight_treats_unknown_as_no_table_limit_problem():
    assert C.planning_weight(None) == 0.0
    assert C.planning_weight(120.0) == 120.0
    spec = C.default_machine_specs()["CT-2"]
    ok, why = C.compatibility(spec, protocol="chest", contrast=True, category="OPD", mobility="ambulatory",
                              weight_kg=C.planning_weight(None))
    assert ok, why


def test_fhir_and_worklist_omit_an_unknown_weight(api, engine, db):
    from datetime import UTC, datetime

    from app.integrations.dicom.worklist import WorklistEntry, entry_dataset
    from app.integrations.fhir.mapping import observations

    seed()
    p = _patient(api)
    obs = observations(db.get(Patient, p["id"]))
    assert not any(o.get("valueQuantity", {}).get("unit") == "kg" for o in obs)
    assert all(o.get("valueQuantity", {}).get("value") is not None for o in obs if "valueQuantity" in o)
    ds = entry_dataset(WorklistEntry(exam_id=1, accession="EX1", patient_id=p["pseudo_id"], sex="U", weight_kg=None,
                                     protocol_code="chest", protocol_name="CT Chest", contrast=True, priority="ROUTINE",
                                     station_ae="CT2", start=datetime(2026, 12, 20, 7, 0, tzinfo=UTC), sps_status="SCHEDULED"))
    assert "PatientWeight" not in ds


def test_emergency_registered_without_answers_stores_not_known(api, engine, db):
    seed()
    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "pulmonary_embolism", "eta_min": 20,
                                                         "source": "ems", "iv_in_situ": None, "egfr_available": None,
                                                         "contrast_screened": None}).json()
    p = db.get(ExaminationOrder, case["exam_id"]).patient
    assert (p.weight_kg, p.iv_in_situ, p.egfr_recent, p.contrast_allergy) == (None, None, None, None)
    assert {"iv_cannulation", "lab_egfr", "screening"} <= {t.kind for t in db.get(ExaminationOrder, case["exam_id"]).prep_tasks}
