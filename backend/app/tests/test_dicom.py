"""DICOM Modality Worklist (MWL) and Modality Performed Procedure Step (MPPS): pure encoding / matching / parsing."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import pytest
from pydicom.dataset import Dataset
from pydicom.uid import UID
from pynetdicom.dsutils import decode, encode

from app.integrations.dicom import mpps as P
from app.integrations.dicom import uids
from app.integrations.dicom import worklist as W

BKK = ZoneInfo("Asia/Bangkok")
ENTRY = W.WorklistEntry(exam_id=7, accession="EX2612150007", patient_id="PX-AB12", sex="F", weight_kg=62.0,
                        protocol_code="brain", protocol_name="Brain non-contrast", contrast=True, priority="STAT",
                        station_ae="CT2", start=datetime(2026, 12, 15, 14, 5, tzinfo=BKK), sps_status="READY")


def test_uids_are_valid_deterministic_and_distinct():
    a = uids.study_uid("EX2612150007")
    assert a == uids.study_uid("EX2612150007") != uids.study_uid("EX2612150008")
    assert UID(a).is_valid and a.startswith("2.25.") and len(a) <= 64
    assert uids.study_uid("EX2612150007") != uids.sps_id("EX2612150007")


def test_worklist_item_carries_the_schedule_and_only_the_pseudonym():
    ds = W.entry_dataset(ENTRY)
    assert ds.SpecificCharacterSet == "ISO_IR 192"
    assert ds.PatientID == "PX-AB12" and str(ds.PatientName) == "PX-AB12" and ds.PatientSex == "F"
    assert float(ds.PatientWeight) == 62.0 and "PatientBirthDate" not in ds  # no identity beyond the pseudonym
    assert "SYNTHETIC" in ds.PatientComments
    assert ds.AccessionNumber == "EX2612150007" and ds.StudyInstanceUID == uids.study_uid("EX2612150007")
    assert ds.RequestedProcedurePriority == "STAT" and ds.RequestedProcedureID == "EX2612150007"
    sps = ds.ScheduledProcedureStepSequence[0]
    assert (sps.Modality, sps.ScheduledStationAETitle) == ("CT", "CT2")
    assert (sps.ScheduledProcedureStepStartDate, sps.ScheduledProcedureStepStartTime) == ("20261215", "140500")
    assert sps.ScheduledProcedureStepStatus == "READY" and sps.ScheduledProcedureStepID == uids.sps_id("EX2612150007")
    assert "contrast" in sps.ScheduledProcedureStepDescription.lower()
    assert sps.ScheduledProtocolCodeSequence[0].CodeValue == "brain"
    assert decode(BytesIO(encode(ds, True, True)), True, True).AccessionNumber == "EX2612150007"  # wire-encodable


def _query(**sps_keys) -> Dataset:
    q = Dataset()
    q.PatientName, q.PatientID, q.AccessionNumber = "", sps_keys.pop("patient_id", ""), ""
    item = Dataset()
    item.Modality = sps_keys.pop("modality", "")
    item.ScheduledStationAETitle = sps_keys.pop("station", "")
    item.ScheduledProcedureStepStartDate = sps_keys.pop("date", "")
    item.ScheduledProcedureStepStartTime = ""
    q.ScheduledProcedureStepSequence = [item]
    return q


@pytest.mark.parametrize("query,hit", [
    (dict(), True),  # empty keys match everything (universal matching)
    (dict(station="CT2"), True), (dict(station="CT1"), False),
    (dict(modality="CT"), True), (dict(modality="MR"), False),
    (dict(date="20261215"), True), (dict(date="20261216"), False),
    (dict(date="20261214-20261216"), True), (dict(date="20261215-"), True), (dict(date="-20261214"), False),
    (dict(patient_id="PX-AB12"), True), (dict(patient_id="PX-*"), True), (dict(patient_id="PX-ZZ??"), False),
])
def test_worklist_matching(query, hit):
    assert W.matches(_query(**query), ENTRY) is hit


def test_worklist_response_returns_only_the_requested_keys():
    r = W.response(_query(station="CT2"), W.entry_dataset(ENTRY))
    assert {e.keyword for e in r} == {"SpecificCharacterSet", "PatientName", "PatientID", "AccessionNumber",
                                      "ScheduledProcedureStepSequence"}
    sps = r.ScheduledProcedureStepSequence[0]
    assert {e.keyword for e in sps} == {"Modality", "ScheduledStationAETitle", "ScheduledProcedureStepStartDate",
                                        "ScheduledProcedureStepStartTime"}
    assert sps.ScheduledProcedureStepStartTime == "140500" and r.PatientID == "PX-AB12"


def test_an_empty_sequence_key_returns_the_whole_sequence():
    # dcm4che's default MWL keys ask for ScheduledProtocolCodeSequence as a zero-item sequence (universal match)
    q = Dataset()
    sps = Dataset()
    sps.ScheduledStationAETitle = ""
    sps.ScheduledProtocolCodeSequence = []
    q.ScheduledProcedureStepSequence = [sps]
    q.ReferencedStudySequence = []  # not held: stays an empty sequence
    r = W.response(q, W.entry_dataset(ENTRY))
    code = r.ScheduledProcedureStepSequence[0].ScheduledProtocolCodeSequence
    assert len(code) == 1 and code[0].CodeValue == "brain" and code[0].CodingSchemeDesignator == "99SMARTCT"
    assert code[0].CodeMeaning and len(r.ReferencedStudySequence) == 0
    full = W.response(_q(ScheduledProcedureStepSequence=[]), W.entry_dataset(ENTRY)).ScheduledProcedureStepSequence
    assert full[0].ScheduledStationAETitle == "CT2" and full[0].ScheduledProcedureStepID
    assert W.entry_dataset(ENTRY).ScheduledProcedureStepSequence[0].ScheduledStationAETitle == "CT2"  # not mutated


def _q(**keys) -> Dataset:
    q = Dataset()
    for k, v in keys.items():
        setattr(q, k, v)
    return q


def _n_create(accession: str | None = "EX2612150007", status: str = "IN PROGRESS", station: str = "CT2") -> Dataset:
    ds = Dataset()
    ds.PerformedProcedureStepStatus, ds.PerformedStationAETitle, ds.Modality = status, station, "CT"
    ds.PerformedProcedureStepStartDate, ds.PerformedProcedureStepStartTime = "20261215", "140812"
    ds.PerformedProcedureStepID = "PPS-1"
    item = Dataset()
    item.AccessionNumber = accession or ""
    item.StudyInstanceUID = uids.study_uid(accession) if accession else ""
    ds.ScheduledStepAttributesSequence = [item]
    return ds


def test_mpps_create_is_parsed():
    step = P.parse_create(_n_create(), "1.2.3.4", calling_ae="CT2")
    assert (step.sop_instance_uid, step.status, step.station_ae, step.accession) == ("1.2.3.4", "IN PROGRESS", "CT2", "EX2612150007")
    assert step.study_uid == uids.study_uid("EX2612150007")
    assert step.reported_start == datetime(2026, 12, 15, 14, 8, 12)
    unscheduled = P.parse_create(_n_create(accession=None, station=""), "1.2.3.5", calling_ae="CT2")
    assert unscheduled.accession is None and unscheduled.station_ae == "CT2"  # falls back to the calling AE


def test_mpps_create_errors_carry_dimse_status_codes():
    with pytest.raises(P.MppsError) as e:
        P.parse_create(_n_create(status="COMPLETED"), "1.2.3.4", calling_ae="CT2")
    assert e.value.status == 0x0106  # an MPPS is created IN PROGRESS
    no_seq = _n_create()
    del no_seq.ScheduledStepAttributesSequence
    with pytest.raises(P.MppsError) as e:
        P.parse_create(no_seq, "1.2.3.4", calling_ae="CT2")
    assert e.value.status == 0x0120


def test_mpps_set_and_state_machine():
    ds = Dataset()
    ds.PerformedProcedureStepStatus = "COMPLETED"
    ds.PerformedProcedureStepEndDate, ds.PerformedProcedureStepEndTime = "20261215", "141930.5"
    status, end = P.parse_set(ds)
    assert status == "COMPLETED" and end == datetime(2026, 12, 15, 14, 19, 30, 500000)
    assert P.parse_set(Dataset()) == (None, None)  # attribute update without a status change
    ds.PerformedProcedureStepStatus = "DONE"
    with pytest.raises(P.MppsError) as e:
        P.parse_set(ds)
    assert e.value.status == 0x0106
    P.check_transition("IN PROGRESS", "COMPLETED")
    P.check_transition("IN PROGRESS", "DISCONTINUED")
    with pytest.raises(P.MppsError) as e:
        P.check_transition("COMPLETED", "IN PROGRESS")
    assert e.value.status == 0x0110 and "A710" in e.value.comment  # PS3.4: final steps may not be updated


def test_patient_sex_uses_the_dicom_values_for_other_and_unknown():
    import dataclasses

    for sex, dicom in (("F", "F"), ("M", "M"), ("O", "O"), ("U", "")):
        assert W.entry_dataset(dataclasses.replace(ENTRY, sex=sex)).PatientSex == dicom, sex
