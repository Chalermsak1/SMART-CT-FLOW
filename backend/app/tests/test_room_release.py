"""Room free: staff release a scanner-driven room whose scanner never reported the end of the procedure."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import (
    ExaminationOrder,
    Notification,
    PerformedProcedureStep,
    PredictionResult,
    QueueEntry,
    ScanSession,
)
from app.scheduler.state import build_state
from app.services import modality as M
from app.services.clock import sim_now
from app.tests.test_dicom_workflow import (
    WAITING,
    _active,
    _n_create,
    _n_set,
    _next_on,
    _scanner_room,
    _switch,
)
from app.tests.test_scenarios_engine import _advance


@pytest.fixture(autouse=True)
def _gateway(dicom_gateway):
    return dicom_gateway


def _release(api, body: dict, mid: str = "CT-2", user: str = "radtech"):
    return api(user, "POST", f"machines/{mid}/release", json=body)


def _room(api, mid: str = "CT-2") -> dict:
    return next(m for m in api("radtech", "GET", "queue/snapshot").json()["machines"] if m["id"] == mid)


def _stuck_scan(api, db, uid: str) -> ExaminationOrder:
    _scanner_room(api, db)
    entry = _next_on(db)
    M.mpps_create(db, _n_create(entry.accession), uid, calling_ae="CT2", now=sim_now(db))
    db.commit()
    return db.get(ExaminationOrder, entry.exam_id)


def test_a_scan_the_scanner_never_closed_is_flagged_and_can_be_released(day, api, db):
    ex = _stuck_scan(api, db, "1.5.1")
    room = _room(api)
    assert room["scanner"]["release"] == {"kind": "session", "exam_id": ex.id, "pseudo_id": ex.patient.pseudo_id,
                                          "since": pytest.approx(sim_now(db).minute, abs=0.01)}
    assert room["scanner"]["overdue_min"] is None
    _advance(api, 60)  # far beyond any CT room time: the scanner has not reported COMPLETED
    room = _room(api)
    assert room["scanner"]["overdue_min"] > 0
    note = db.scalars(select(Notification).where(Notification.kind == "dicom.overdue")).all()
    assert len(note) == 1 and "Room free" in note[0].body

    assert _release(api, {"exam_id": ex.id, "outcome": "scanned"}, user="er.staff").status_code == 403
    assert _release(api, {"exam_id": ex.id + 1, "outcome": "scanned"}).status_code == 409  # not who is in the room
    r = _release(api, {"exam_id": ex.id, "outcome": "scanned"})
    assert r.status_code == 200, r.text
    db.expire_all()
    ex = db.get(ExaminationOrder, ex.id)
    sess = db.scalars(select(ScanSession).where(ScanSession.exam_id == ex.id)).one()
    assert ex.status == "completed" and ex.room_out_at is not None and _active(db) is None
    assert sess.status == "completed" and sess.total_room_min is None  # not a measurement: kept out of calibration
    assert ex.actual_room_min is None
    assert all(p.actual is None for p in db.scalars(select(PredictionResult).where(PredictionResult.exam_id == ex.id)))
    assert db.scalars(select(QueueEntry).where(QueueEntry.exam_id == ex.id)).one().status == "done"
    pps = db.scalars(select(PerformedProcedureStep).where(PerformedProcedureStep.sop_instance_uid == "1.5.1")).one()
    assert pps.status == "IN PROGRESS" and pps.released_at is not None  # the scanner's report is not rewritten
    assert build_state(db, sim_now(db)).machines["CT-2"].available_at <= sim_now(db).minute + 0.01
    room = _room(api)
    assert room["scanner"]["release"] is None and room["phase"] == "idle"
    assert _release(api, {"exam_id": ex.id, "outcome": "scanned"}).status_code == 409  # nothing left to release

    # The scanner's late report is accepted and changes nothing; the room can go back to the simulation.
    M.mpps_set(db, "1.5.1", _n_set("COMPLETED"), now=sim_now(db))
    db.commit()
    assert db.get(ExaminationOrder, ex.id).status == "completed"
    assert _switch(api, source="simulation").status_code == 200


def test_released_unscanned_patient_goes_back_to_the_queue(day, api, db):
    ex = _stuck_scan(api, db, "1.5.2")
    r = _release(api, {"exam_id": ex.id, "outcome": "not_scanned"})
    assert r.status_code == 200, r.text
    db.expire_all()
    ex = db.get(ExaminationOrder, ex.id)
    assert ex.status in WAITING and ex.room_in_at is None and _active(db) is None
    assert db.scalars(select(QueueEntry).where(QueueEntry.exam_id == ex.id)).one().status == "waiting"
    assert ex.accession in {i.accession for i in M.worklist_entries(db, sim_now(db))}


def test_releasing_an_unscheduled_procedure_frees_the_room(day, api, db):
    _scanner_room(api, db)
    M.mpps_create(db, _n_create(None), "1.5.3", calling_ae="CT2", now=sim_now(db))
    db.commit()
    assert _room(api)["scanner"]["release"]["kind"] == "unscheduled"
    assert build_state(db, sim_now(db)).machines["CT-2"].available_at > sim_now(db).minute + 1
    assert _release(api, {"exam_id": None, "outcome": "scanned"}).status_code == 200
    db.expire_all()
    assert build_state(db, sim_now(db)).machines["CT-2"].available_at <= sim_now(db).minute + 0.01
    assert not _room(api)["scanner"]["unscheduled_in_progress"]


def test_a_simulated_room_cannot_be_released(day, api, db):
    r = _release(api, {"exam_id": None, "outcome": "scanned"}, mid="CT-1")
    assert r.status_code == 409 and "scanner" in r.json()["error"]["message"]
