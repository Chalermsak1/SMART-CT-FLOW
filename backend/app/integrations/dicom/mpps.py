"""Modality Performed Procedure Step (PS3.4 Annex F.7): parsing N-CREATE / N-SET and the step's state machine.

Failures carry the DIMSE status the SCP must return, so the scanner sees a standard error.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from pydicom.dataset import Dataset
from pydicom.valuerep import DA, TM

IN_PROGRESS, COMPLETED, DISCONTINUED = "IN PROGRESS", "COMPLETED", "DISCONTINUED"
STATUSES = (IN_PROGRESS, COMPLETED, DISCONTINUED)

# DIMSE status codes (PS3.7 Annex C)
PROCESSING_FAILURE = 0x0110
DUPLICATE_INSTANCE = 0x0111
NO_SUCH_INSTANCE = 0x0112
INVALID_VALUE = 0x0106
MISSING_ATTRIBUTE = 0x0120


class MppsError(Exception):
    def __init__(self, status: int, comment: str) -> None:
        super().__init__(comment)
        self.status, self.comment = status, comment


@dataclass(frozen=True)
class PerformedStep:
    sop_instance_uid: str
    status: str
    station_ae: str
    accession: str | None
    study_uid: str | None
    sps_id: str | None
    pps_id: str | None
    reported_start: datetime | None


def _text(ds: Dataset, keyword: str) -> str | None:
    v = ds.get(keyword)
    v = "" if v is None else str(v).strip()
    return v or None


def _datetime(date: str | None, time: str | None) -> datetime | None:
    if not date:
        return None
    try:
        d = DA(date)
        t = TM(time) if time else None
    except ValueError:
        return None
    return datetime.combine(d, t) if t is not None else datetime(d.year, d.month, d.day)


def parse_create(ds: Dataset, sop_instance_uid: str, *, calling_ae: str) -> PerformedStep:
    status = _text(ds, "PerformedProcedureStepStatus")
    if status is None:
        raise MppsError(MISSING_ATTRIBUTE, "Performed Procedure Step Status is required")
    if status != IN_PROGRESS:
        raise MppsError(INVALID_VALUE, f"an MPPS is created IN PROGRESS, not {status}")
    seq = ds.get("ScheduledStepAttributesSequence")
    if not seq:
        raise MppsError(MISSING_ATTRIBUTE, "Scheduled Step Attributes Sequence is required")
    item = next((i for i in seq if _text(i, "AccessionNumber") or _text(i, "StudyInstanceUID")), seq[0])
    return PerformedStep(
        sop_instance_uid=sop_instance_uid, status=status,
        station_ae=_text(ds, "PerformedStationAETitle") or calling_ae.strip(),
        accession=_text(item, "AccessionNumber"), study_uid=_text(item, "StudyInstanceUID"),
        sps_id=_text(item, "ScheduledProcedureStepID"), pps_id=_text(ds, "PerformedProcedureStepID"),
        reported_start=_datetime(_text(ds, "PerformedProcedureStepStartDate"), _text(ds, "PerformedProcedureStepStartTime")))


def parse_set(ds: Dataset) -> tuple[str | None, datetime | None]:
    """(new status or None for an attribute-only update, reported end time)."""
    status = _text(ds, "PerformedProcedureStepStatus")
    if status is not None and status not in STATUSES:
        raise MppsError(INVALID_VALUE, f"unknown Performed Procedure Step Status {status}")
    return status, _datetime(_text(ds, "PerformedProcedureStepEndDate"), _text(ds, "PerformedProcedureStepEndTime"))


def check_transition(current: str, new: str | None) -> None:
    if current != IN_PROGRESS:
        raise MppsError(PROCESSING_FAILURE, f"A710: Performed Procedure Step is {current} and may no longer be updated")
    if new is not None and new not in STATUSES:
        raise MppsError(INVALID_VALUE, f"unknown Performed Procedure Step Status {new}")
