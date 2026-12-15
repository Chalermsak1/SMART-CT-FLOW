"""Modality Worklist items (PS3.4 Annex K) and C-FIND matching (PS3.4 C.2.2.2) for the approved CT schedule.

Only the pseudonym leaves the system: Patient Name and Patient ID are the pseudonymous ID, no birth date or real
identity exists, and every item says it is synthetic.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from datetime import datetime

from pydicom.dataset import Dataset
from pydicom.sequence import Sequence

from app.integrations.dicom import uids

CHARSET = "ISO_IR 192"  # UTF-8
SYNTHETIC_NOTE = "SYNTHETIC demo data - not a real patient (Smart CT Flow prototype)"
CODING_SCHEME = "99SMARTCT"  # private coding scheme for the local protocol catalogue


@dataclass(frozen=True)
class WorklistEntry:
    exam_id: int
    accession: str
    patient_id: str
    sex: str
    weight_kg: float | None
    protocol_code: str
    protocol_name: str
    contrast: bool
    priority: str  # STAT / HIGH / ROUTINE
    station_ae: str
    start: datetime  # planned start, timezone-aware hospital time
    sps_status: str  # SCHEDULED / ARRIVED / READY


def entry_dataset(e: WorklistEntry) -> Dataset:
    ds = Dataset()
    ds.SpecificCharacterSet = CHARSET
    ds.PatientName = e.patient_id
    ds.PatientID = e.patient_id
    ds.IssuerOfPatientID = "SMARTCT"
    ds.PatientSex = e.sex if e.sex in ("F", "M", "O") else ""  # DICOM: M, F, O; unknown is sent empty (type 2)
    if e.weight_kg:
        ds.PatientWeight = f"{e.weight_kg:.1f}"
    ds.PatientComments = SYNTHETIC_NOTE
    ds.AccessionNumber = e.accession
    ds.StudyInstanceUID = uids.study_uid(e.accession)
    ds.RequestedProcedureID = e.accession[:16]
    ds.RequestedProcedureDescription = e.protocol_name[:64]
    ds.RequestedProcedurePriority = e.priority
    if e.contrast:
        ds.RequestedContrastAgent = "IV contrast"
    sps = Dataset()
    sps.Modality = "CT"
    sps.ScheduledStationAETitle = e.station_ae
    sps.ScheduledProcedureStepStartDate = e.start.strftime("%Y%m%d")
    sps.ScheduledProcedureStepStartTime = e.start.strftime("%H%M%S")
    sps.ScheduledProcedureStepID = uids.sps_id(e.accession)
    sps.ScheduledProcedureStepDescription = f"{e.protocol_name}{' with IV contrast' if e.contrast else ''}"[:64]
    sps.ScheduledProcedureStepStatus = e.sps_status
    code = Dataset()
    code.CodeValue, code.CodingSchemeDesignator, code.CodeMeaning = e.protocol_code, CODING_SCHEME, e.protocol_name[:64]
    sps.ScheduledProtocolCodeSequence = Sequence([code])
    ds.ScheduledProcedureStepSequence = Sequence([sps])
    return ds


def _wildcard(pattern: str) -> re.Pattern[str]:
    return re.compile("".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern) + r"\Z", re.S)


def _range(value: str, query: str) -> bool:
    lo, _, hi = query.partition("-")
    return (not lo or value >= lo) and (not hi or value <= hi)


def _match_value(vr: str, query: str, value: str) -> bool:
    if vr in ("DA", "TM", "DT") and "-" in query:
        return bool(value) and _range(value, query)
    if vr in ("DA", "TM", "DT", "UI"):
        return value == query
    return bool(_wildcard(query).match(value))


def _match_ds(query: Dataset, item: Dataset) -> bool:
    for elem in query:
        if elem.keyword == "SpecificCharacterSet":
            continue
        if elem.VR == "SQ":
            if not elem.value:
                continue
            candidates = item.get(elem.keyword) or []
            if not any(_match_ds(elem.value[0], c) for c in candidates):
                return False
            continue
        q = "" if elem.value is None else str(elem.value).strip()
        if not q or q == "*":
            continue  # universal matching
        if elem.tag not in item:
            return False
        if not _match_value(elem.VR, q, str(item[elem.tag].value or "").strip()):
            return False
    return True


def matches(query: Dataset, entry: WorklistEntry) -> bool:
    return _match_ds(query, entry_dataset(entry))


def response(query: Dataset, full: Dataset) -> Dataset:
    """The matched item, reduced to the attributes the query asked for (zero-length when not held)."""
    out = Dataset()
    out.SpecificCharacterSet = full.get("SpecificCharacterSet", CHARSET)
    for elem in query:
        if elem.keyword == "SpecificCharacterSet":
            continue
        if elem.VR == "SQ":
            src = full.get(elem.keyword) or []
            if not elem.value:  # zero-item key: universal match, the whole sequence is returned
                items = [copy.deepcopy(c) for c in src]
            else:  # one-item key: each held item that matches, reduced to the item's keys
                items = [response(elem.value[0], c) for c in src if _match_ds(elem.value[0], c)]
                for it in items:
                    del it.SpecificCharacterSet
            setattr(out, elem.keyword, Sequence(items))
        elif elem.tag in full:
            out[elem.tag] = full[elem.tag]
        else:
            out.add_new(elem.tag, elem.VR, None)
    return out
