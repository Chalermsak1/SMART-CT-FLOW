"""The DICOM gateway on a real TCP port: C-ECHO, Modality Worklist C-FIND and MPPS N-CREATE / N-SET (pynetdicom SCU)."""

from __future__ import annotations

from pydicom.dataset import Dataset
from pynetdicom import AE
from pynetdicom.sop_class import ModalityPerformedProcedureStep, ModalityWorklistInformationFind, Verification
from sqlalchemy import select

from app.integrations.dicom.server import DicomGateway
from app.models import IntegrationMessage, PerformedProcedureStep
from app.tests.test_dicom_workflow import _n_create, _n_set, _scanner_room


def _assoc(gw: DicomGateway, calling: str = "CT2"):
    ae = AE(ae_title=calling)
    for ctx in (Verification, ModalityWorklistInformationFind, ModalityPerformedProcedureStep):
        ae.add_requested_context(ctx)
    return ae.associate("127.0.0.1", gw.port, ae_title="SMARTCT")


def _mwl_query(station: str) -> Dataset:
    q = Dataset()
    q.PatientName = q.PatientID = q.AccessionNumber = q.StudyInstanceUID = q.RequestedProcedurePriority = ""
    sps = Dataset()
    sps.Modality, sps.ScheduledStationAETitle = "CT", station
    sps.ScheduledProcedureStepStartDate = sps.ScheduledProcedureStepStartTime = ""
    sps.ScheduledProcedureStepStatus = ""
    q.ScheduledProcedureStepSequence = [sps]
    return q


def test_echo_worklist_and_mpps_over_the_network(day, api, db, dicom_gateway):
    gateway = dicom_gateway
    assert gateway.running
    # Hand the room over first, as a console queries the worklist when it is ready for the next patient: while the
    # simulated patient in CT-2 finishes, the idle simulated CT-1 may take a waiting CT-2 patient (lane assist), so a
    # worklist read before that would be stale and the gateway would rightly refuse to start a completed exam.
    _scanner_room(api, db)
    assoc = _assoc(gateway)
    assert assoc.is_established
    assert assoc.send_c_echo().Status == 0x0000
    found = [(s.Status, ds) for s, ds in assoc.send_c_find(_mwl_query("CT2"), ModalityWorklistInformationFind) if s]
    assoc.release()
    items = [ds for status, ds in found if status == 0xFF00]
    assert items and found[-1][0] == 0x0000
    assert all(ds.ScheduledProcedureStepSequence[0].ScheduledStationAETitle == "CT2" for ds in items)
    assert "PatientWeight" not in items[0]  # only the requested keys come back
    first = items[0]

    assoc = _assoc(gateway)
    create = _n_create(first.AccessionNumber)
    create.PatientName, create.PatientBirthDate = "DOE^JOHN", "19500101"  # what a console might add
    status, _ = assoc.send_n_create(create, ModalityPerformedProcedureStep, "1.2.826.0.1.3680043.10.99")
    assert status.Status == 0x0000
    status, _ = assoc.send_n_set(_n_set("COMPLETED"), ModalityPerformedProcedureStep, "1.2.826.0.1.3680043.10.99")
    assert status.Status == 0x0000
    status, _ = assoc.send_n_set(_n_set("COMPLETED"), ModalityPerformedProcedureStep, "1.2.826.0.1.3680043.10.99")
    assert status.Status == 0x0110 and "A710" in str(status.get("ErrorComment", ""))  # final step is read-only
    assoc.release()

    db.expire_all()
    pps = db.scalars(select(PerformedProcedureStep)).one()
    assert pps.status == "COMPLETED" and pps.accession == first.AccessionNumber
    logged = db.scalars(select(IntegrationMessage).where(IntegrationMessage.resource_type.like("DICOM%"))).all()
    kinds = [m.resource_type for m in logged]
    assert "DICOM MWL C-FIND" in kinds and "DICOM MPPS N-CREATE" in kinds and kinds.count("DICOM MPPS N-SET") == 2
    assert [m.valid for m in logged if m.resource_type == "DICOM MPPS N-SET"] == [True, False]
    text = repr([m.payload for m in logged])
    assert "DOE" not in text and "19500101" not in text  # identity never stored


def test_unknown_calling_ae_is_rejected(dicom_gateway):
    assoc = _assoc(dicom_gateway, calling="INTRUDER")
    assert not assoc.is_established and assoc.is_rejected


def test_a_room_goes_to_its_scanner_only_while_the_gateway_listens(day, api):
    # with no gateway no scanner could start a patient, and the room would stall
    r = api("radtech", "PUT", "machines/CT-2/progress-source", json={"source": "modality"})
    assert r.status_code == 409 and "gateway" in r.json()["error"]["message"]
    snap = api("radtech", "GET", "queue/snapshot").json()
    assert snap["dicom"]["listening"] is False
    assert {m["id"]: m["scanner"]["progress_source"] for m in snap["machines"]} == {"CT-1": "simulation",
                                                                                     "CT-2": "simulation"}


def test_an_unexpected_failure_is_a_processing_failure_and_is_logged(day, db, dicom_gateway, monkeypatch):
    from app.services import modality as M

    def broken(*_a, **_k):
        raise RuntimeError("database went away")
    monkeypatch.setattr(M, "mpps_create", broken)  # fault injection: the scanner must still get a DIMSE answer
    assoc = _assoc(dicom_gateway)
    status, _ = assoc.send_n_create(_n_create("EX-X"), ModalityPerformedProcedureStep, "1.2.826.0.1.3680043.10.98")
    assoc.release()
    assert status.Status == 0x0110
    db.expire_all()
    row = db.scalars(select(IntegrationMessage).where(IntegrationMessage.logical_id == "1.2.826.0.1.3680043.10.98")).one()
    assert row.valid is False and row.errors[0]["status"] == "0x0110" and "database went away" not in str(row.errors)
