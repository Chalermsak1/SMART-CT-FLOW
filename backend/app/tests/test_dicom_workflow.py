"""Scanner-driven rooms: the worklist serves the approved schedule; MPPS from the scanner drives the room."""

from __future__ import annotations

import pytest
from pydicom.dataset import Dataset
from sqlalchemy import select

from app.integrations.dicom import mpps as P
from app.integrations.dicom import uids
from app.models import (
    CTMachine, EmergencyCase, ExaminationOrder, Notification, PerformedProcedureStep, PredictionResult, QueueEntry, ScanSession,
)
from app.scheduler.state import build_state
from app.services import modality as M
from app.services.clock import sim_now
from app.tests.conftest import seed
from app.tests.test_scenarios_engine import _advance

WAITING = ("scheduled", "arrived", "preparing", "ready")


@pytest.fixture(autouse=True)
def _gateway(dicom_gateway):
    """Rooms are handed to their scanner only while the DICOM gateway listens."""
    return dicom_gateway


def _switch(api, source: str = "modality", mid: str = "CT-2", user: str = "radtech"):
    return api(user, "PUT", f"machines/{mid}/progress-source", json={"source": source})


def _active(db, mid: str = "CT-2") -> ScanSession | None:
    db.expire_all()
    return db.scalars(select(ScanSession).where(ScanSession.machine_id == mid, ScanSession.status == "active")).first()


def _scanner_room(api, db, mid: str = "CT-2") -> None:
    """Switch the room to its scanner and let the simulated patient already inside finish."""
    assert _switch(api, mid=mid).status_code == 200
    for _ in range(30):
        if _active(db, mid) is None:
            return
        _advance(api, 5)
    raise AssertionError("simulated patient never left the room")


def _n_create(accession: str | None, station: str = "CT2") -> Dataset:
    ds = Dataset()
    ds.PerformedProcedureStepStatus, ds.PerformedStationAETitle, ds.Modality = "IN PROGRESS", station, "CT"
    ds.PerformedProcedureStepStartDate, ds.PerformedProcedureStepStartTime = "20261215", "100000"
    item = Dataset()
    item.AccessionNumber = accession or ""
    item.StudyInstanceUID = uids.study_uid(accession) if accession else ""
    ds.ScheduledStepAttributesSequence = [item]
    return ds


def _n_set(status: str) -> Dataset:
    ds = Dataset()
    ds.PerformedProcedureStepStatus = status
    ds.PerformedProcedureStepEndDate, ds.PerformedProcedureStepEndTime = "20261215", "101500"
    return ds


def _next_on(db, ae: str = "CT2"):
    return next(e for e in M.worklist_entries(db, sim_now(db)) if e.station_ae == ae)


def test_worklist_serves_the_approved_schedule_only(day, api, db):
    now = sim_now(db)
    plan = api("radtech", "GET", "scheduler/plans/active").json()
    exams = {e.id: e for e in db.scalars(select(ExaminationOrder)).all()}
    want = sorted((a["start_min"], exams[a["exam_id"]].accession) for a in plan["assignments"]
                  if exams[a["exam_id"]].status in WAITING)
    items = M.worklist_entries(db, now)
    assert [i.accession for i in items] == [acc for _, acc in want] and items  # by planned start
    assert {i.station_ae for i in items} == {"CT1", "CT2"}
    q = Dataset()
    q.AccessionNumber = ""
    sps = Dataset()
    sps.ScheduledStationAETitle = "CT1"
    q.ScheduledProcedureStepSequence = [sps]
    ct1 = M.worklist(db, now, q)
    assert ct1 and all(r.ScheduledProcedureStepSequence[0].ScheduledStationAETitle == "CT1" for r in ct1)

    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke"}).json()
    em = db.get(ExaminationOrder, case["exam_id"])
    assert em.accession not in {i.accession for i in M.worklist_entries(db, sim_now(db))}  # proposed: not on a console
    act = api("radtech", "GET", "scheduler/plans/active").json()
    ok = api("radtech", "POST", f"emergencies/{case['id']}/approve", json={"expected_active_version": act["version"]})
    assert ok.status_code == 200, ok.text
    db.expire_all()
    mine = next(i for i in M.worklist_entries(db, sim_now(db)) if i.accession == em.accession)
    assert mine.priority == "STAT" and mine.station_ae == db.get(CTMachine, case["recommended_machine"]).ae_title


def test_switching_a_room_to_its_scanner(day, api, db):
    assert _switch(api, source="bogus").status_code == 422
    assert _switch(api, user="nurse").status_code == 403
    r = _switch(api)
    assert r.status_code == 200 and r.json()["machine"]["progress_source"] == "modality"
    assert r.json()["machine"]["ae_title"] == "CT2"
    since = sim_now(db).minute
    for _ in range(30):
        if _active(db) is None:
            break
        _advance(api, 5)
    _advance(api, 20)
    db.expire_all()
    started = db.scalars(select(ScanSession).where(ScanSession.machine_id == "CT-2")).all()
    assert not [s for s in started if sim_now(db).minutes(s.room_in_at) > since + 0.01]  # nobody started by the simulation
    seed()  # a scenario reset is fully simulated again
    db.expire_all()
    assert db.get(CTMachine, "CT-2").progress_source == "simulation"


def test_scanner_reports_drive_the_room_and_the_active_scan_is_protected(day, api, db):
    _scanner_room(api, db)
    entry = _next_on(db)
    uid = "1.2.826.0.1.3680043.10.1"
    pps = M.mpps_create(db, _n_create(entry.accession), uid, calling_ae="CT2", now=sim_now(db))
    db.commit()
    assert pps.exam_id == entry.exam_id and pps.status == "IN PROGRESS" and not pps.unscheduled
    sess = _active(db)
    ex = db.get(ExaminationOrder, entry.exam_id)
    assert sess.exam_id == ex.id and sess.source == "modality" and ex.status == "scanning"
    assert entry.accession not in {i.accession for i in M.worklist_entries(db, sim_now(db))}

    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke"}).json()
    plan = api("radtech", "GET", f"scheduler/plans/{case['proposed_plan_id']}").json()
    rows = {a["exam_id"]: a for a in plan["assignments"]}
    assert rows[ex.id]["locked"] and rows[ex.id]["machine_id"] == "CT-2"
    if rows[case["exam_id"]]["machine_id"] == "CT-2":
        assert rows[case["exam_id"]]["start_min"] >= rows[ex.id]["end_min"] - 0.11  # never interrupts the scan

    _advance(api, 30)  # longer than any scan: only the scanner may end it
    db.expire_all()
    assert db.get(ExaminationOrder, ex.id).status == "scanning" and _active(db).id == sess.id
    M.mpps_set(db, uid, _n_set("COMPLETED"), now=sim_now(db))
    db.commit()
    ex = db.get(ExaminationOrder, ex.id)
    assert ex.status == "turnover" and ex.scan_end_at is not None
    assert db.scalars(select(PerformedProcedureStep).where(PerformedProcedureStep.sop_instance_uid == uid)).one().reported_end
    _advance(api, 15)  # estimated turnover elapses
    db.expire_all()
    ex = db.get(ExaminationOrder, ex.id)
    assert ex.status == "completed" and _active(db) is None and ex.actual_room_min > 30
    assert db.scalars(select(QueueEntry).where(QueueEntry.exam_id == ex.id)).one().status == "done"
    pred = db.scalars(select(PredictionResult).where(PredictionResult.exam_id == ex.id)).all()
    assert pred and pred[-1].actual == pytest.approx(ex.actual_room_min)  # feeds prediction accuracy


def test_next_procedure_closes_a_room_still_in_turnover(day, api, db):
    _scanner_room(api, db)
    first = _next_on(db)
    M.mpps_create(db, _n_create(first.accession), "1.2.3.1", calling_ae="CT2", now=sim_now(db))
    M.mpps_set(db, "1.2.3.1", _n_set("COMPLETED"), now=sim_now(db))
    db.commit()
    second = _next_on(db)
    M.mpps_create(db, _n_create(second.accession), "1.2.3.2", calling_ae="CT2", now=sim_now(db))
    db.commit()
    db.expire_all()
    assert db.get(ExaminationOrder, first.exam_id).status == "completed"
    assert _active(db).exam_id == second.exam_id


def test_mpps_errors_use_dimse_status_codes(day, api, db):
    now = sim_now(db)
    done = db.scalars(select(ExaminationOrder).where(ExaminationOrder.status == "completed")).first()
    with pytest.raises(P.MppsError) as e:
        M.mpps_create(db, _n_create(_next_on(db, "CT1").accession, station="CT1"), "1.9.1", calling_ae="CT1", now=now)
    assert e.value.status == 0x0110 and "simulat" in e.value.comment
    with pytest.raises(P.MppsError) as e:
        M.mpps_create(db, _n_create(None, station="CT9"), "1.9.2", calling_ae="CT9", now=now)
    assert e.value.status == 0x0110 and "CT9" in e.value.comment
    _scanner_room(api, db)
    now = sim_now(db)
    with pytest.raises(P.MppsError) as e:
        M.mpps_create(db, _n_create(done.accession), "1.9.3", calling_ae="CT2", now=now)
    assert e.value.status == 0x0110  # already performed
    M.mpps_create(db, _n_create(_next_on(db).accession), "1.9.4", calling_ae="CT2", now=now)
    with pytest.raises(P.MppsError) as e:
        M.mpps_create(db, _n_create(_next_on(db).accession), "1.9.4", calling_ae="CT2", now=now)
    assert e.value.status == 0x0111  # duplicate SOP instance
    with pytest.raises(P.MppsError) as e:
        M.mpps_set(db, "1.9.404", _n_set("COMPLETED"), now=now)
    assert e.value.status == 0x0112
    M.mpps_set(db, "1.9.4", _n_set("COMPLETED"), now=now)
    with pytest.raises(P.MppsError) as e:
        M.mpps_set(db, "1.9.4", _n_set("DISCONTINUED"), now=now)
    assert e.value.status == 0x0110 and "A710" in e.value.comment


def test_unscheduled_procedure_keeps_the_room_busy(day, api, db):
    _scanner_room(api, db)
    now = sim_now(db)
    pps = M.mpps_create(db, _n_create(None), "1.7.1", calling_ae="CT2", now=now)
    db.commit()
    assert pps.unscheduled and pps.exam_id is None
    assert db.scalars(select(Notification).where(Notification.kind == "dicom.unscheduled")).first() is not None
    assert build_state(db, sim_now(db)).machines["CT-2"].available_at > now.minute + 1  # room busy in the plan
    snap = api("radtech", "GET", "queue/snapshot").json()
    assert next(m for m in snap["machines"] if m["id"] == "CT-2")["scanner"]["unscheduled_in_progress"]
    r = _switch(api, source="simulation")
    assert r.status_code == 409  # cannot hand a room back to the simulation mid-procedure
    M.mpps_set(db, "1.7.1", _n_set("COMPLETED"), now=sim_now(db))
    db.commit()
    assert build_state(db, sim_now(db)).machines["CT-2"].available_at <= sim_now(db).minute + 0.01
    assert _switch(api, source="simulation").status_code == 200


def test_discontinued_scan_goes_back_to_staff(day, api, db):
    _scanner_room(api, db)
    entry = _next_on(db)
    M.mpps_create(db, _n_create(entry.accession), "1.8.1", calling_ae="CT2", now=sim_now(db))
    M.mpps_set(db, "1.8.1", _n_set("DISCONTINUED"), now=sim_now(db))
    db.commit()
    db.expire_all()
    ex = db.get(ExaminationOrder, entry.exam_id)
    assert _active(db) is None and ex.status in WAITING and ex.room_in_at is None
    assert db.scalars(select(QueueEntry).where(QueueEntry.exam_id == ex.id)).one().status == "waiting"
    assert entry.accession in {i.accession for i in M.worklist_entries(db, sim_now(db))}  # back on the list
    assert db.scalars(select(Notification).where(Notification.kind == "dicom.discontinued")).first() is not None


def test_dicom_status_and_console_worklist_api(day, api):
    st = api("radtech", "GET", "dicom/status").json()
    assert st["listening"] is True and st["port"] == _gateway_port()
    assert st["enabled"] is False  # the setting; this test starts the gateway itself
    assert [(r["id"], r["ae_title"], r["progress_source"]) for r in st["rooms"]] == [
        ("CT-1", "CT1", "simulation"), ("CT-2", "CT2", "simulation")]
    assert all(r["occupied_by"] is None or r["occupied_by"]["source"] == "simulation" for r in st["rooms"])
    wl = api("radtech", "GET", "dicom/worklist", params={"station": "CT2"}).json()
    assert wl and {w["station_ae"] for w in wl} == {"CT2"} and wl == sorted(wl, key=lambda w: w["start"])


def test_production_requires_a_scanner_allow_list():
    from app.core.config import Settings

    base = dict(environment="production", jwt_secret="x" * 40, demo_password="not-the-default-1", dicom_enabled=True)
    with pytest.raises(ValueError, match="DICOM_ALLOWED_AETS"):
        Settings(**base)
    assert Settings(**base, dicom_allowed_aets="CT1, CT2").dicom_allowed_aet_set == {"CT1", "CT2"}


def _gateway_port() -> int:
    from app.integrations.dicom import server

    return server.gateway.port


def test_an_approval_is_refused_when_a_patient_started_in_another_room_after_the_preview(day, api, db):
    """H-03 / A-10: the proposal put a waiting patient in CT-1; the CT-2 scanner then started that patient. Approving
    the proposal now would book them in two rooms, so it is refused until someone asks for a new preview."""
    _scanner_room(api, db, mid="CT-2")
    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke"}).json()
    plan = api("radtech", "GET", f"scheduler/plans/{case['proposed_plan_id']}").json()
    db.expire_all()
    moved = next(a for a in sorted(plan["assignments"], key=lambda a: a["start_min"])
                 if not a["locked"] and a["machine_id"] == "CT-1" and a["exam_id"] != case["exam_id"]
                 and db.get(ExaminationOrder, a["exam_id"]).status in WAITING)
    ex = db.get(ExaminationOrder, moved["exam_id"])
    M.mpps_create(db, _n_create(ex.accession), "1.2.826.0.1.3680043.10.310", calling_ae="CT2", now=sim_now(db))
    db.commit()
    act = api("radtech", "GET", "scheduler/plans/active").json()
    r = api("radiologist", "POST", f"emergencies/{case['id']}/approve", json={"expected_active_version": act["version"]})
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "stale_schedule_version"
    assert f"{ex.accession} started on CT-2" in r.json()["error"]["message"]
    db.expire_all()
    assert db.get(EmergencyCase, case["id"]).status == "proposed"  # nothing was committed
    assert api("radtech", "GET", "scheduler/plans/active").json()["version"] == act["version"]
