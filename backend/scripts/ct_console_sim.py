"""Simulated CT console: drives one scanner-driven room through Smart CT Flow's DICOM gateway.

It does what a CT console does, over standard DICOM only:
  1. queries the Modality Worklist (C-FIND) for its own station AE title;
  2. picks the next patient (READY first, then ARRIVED, then SCHEDULED) and reports MPPS IN PROGRESS (N-CREATE);
  3. waits while it "scans", then reports MPPS COMPLETED (N-SET), or DISCONTINUED with --discontinue, or nothing
     with --lose-end (a lost report: staff release the room with Room free).

This is a stand-in for a real scanner for demos and tests. Synthetic data only; it was not validated on a scanner.

    SMARTCT_DICOM_ENABLED=true uvicorn app.main:app --port 18110    # gateway on 127.0.0.1:11112
    python scripts/ct_console_sim.py --ae CT2 --api http://localhost:18110 --switch --scans 3 --scan-seconds 20

--switch hands the room to its scanner first through the REST API (as user radtech; the password comes from
SMARTCT_DEMO_PASSWORD). The room's simulation stops and only this console's reports move it.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime

from pydicom.dataset import Dataset
from pydicom.uid import generate_uid
from pynetdicom import AE
from pynetdicom.sop_class import ModalityPerformedProcedureStep, ModalityWorklistInformationFind

PICK_ORDER = ("READY", "ARRIVED", "SCHEDULED")


def _dt(when: datetime) -> tuple[str, str]:
    return when.strftime("%Y%m%d"), when.strftime("%H%M%S")


def worklist_query(station: str) -> Dataset:
    q = Dataset()
    for kw in ("PatientName", "PatientID", "PatientSex", "PatientWeight", "AccessionNumber", "StudyInstanceUID",
               "RequestedProcedureID", "RequestedProcedureDescription", "RequestedProcedurePriority"):
        setattr(q, kw, "")
    sps = Dataset()
    sps.Modality, sps.ScheduledStationAETitle = "CT", station
    for kw in ("ScheduledProcedureStepStartDate", "ScheduledProcedureStepStartTime", "ScheduledProcedureStepID",
               "ScheduledProcedureStepDescription", "ScheduledProcedureStepStatus"):
        setattr(sps, kw, "")
    sps.ScheduledProtocolCodeSequence = []
    q.ScheduledProcedureStepSequence = [sps]
    return q


def in_progress(item: Dataset, station: str, when: datetime) -> Dataset:
    """MPPS N-CREATE attributes (PS3.4 F.7.2.1), copied from the worklist item as a console would."""
    sps = item.ScheduledProcedureStepSequence[0]
    ds = Dataset()
    ds.SpecificCharacterSet = "ISO_IR 192"
    step = Dataset()
    step.StudyInstanceUID, step.AccessionNumber = item.StudyInstanceUID, item.AccessionNumber
    step.RequestedProcedureID = item.get("RequestedProcedureID", "")
    step.RequestedProcedureDescription = item.get("RequestedProcedureDescription", "")
    step.ScheduledProcedureStepID = sps.get("ScheduledProcedureStepID", "")
    step.ScheduledProcedureStepDescription = sps.get("ScheduledProcedureStepDescription", "")
    step.ScheduledProtocolCodeSequence = sps.get("ScheduledProtocolCodeSequence", [])
    step.ReferencedStudySequence = []
    ds.ScheduledStepAttributesSequence = [step]
    ds.PatientName, ds.PatientID = item.PatientName, item.PatientID
    ds.PatientBirthDate, ds.PatientSex = "", item.get("PatientSex", "")
    ds.ReferencedPatientSequence = []
    ds.PerformedProcedureStepID = f"P{when:%H%M%S}"
    ds.PerformedStationAETitle, ds.PerformedStationName, ds.PerformedLocation = station, f"{station} console", ""
    ds.PerformedProcedureStepStartDate, ds.PerformedProcedureStepStartTime = _dt(when)
    ds.PerformedProcedureStepEndDate = ds.PerformedProcedureStepEndTime = ""
    ds.PerformedProcedureStepStatus = "IN PROGRESS"
    ds.PerformedProcedureStepDescription = step.ScheduledProcedureStepDescription
    ds.PerformedProcedureTypeDescription = ""
    ds.ProcedureCodeSequence = []
    ds.Modality, ds.StudyID = "CT", ""
    ds.PerformedProtocolCodeSequence = step.ScheduledProtocolCodeSequence
    ds.PerformedSeriesSequence = []
    return ds


def final(status: str, item: Dataset, when: datetime) -> Dataset:
    """MPPS N-SET: the final state, with the performed series a console reports on completion."""
    ds = Dataset()
    ds.PerformedProcedureStepStatus = status
    ds.PerformedProcedureStepEndDate, ds.PerformedProcedureStepEndTime = _dt(when)
    if status == "COMPLETED":
        series = Dataset()
        series.PerformingPhysicianName = series.OperatorsName = ""
        series.ProtocolName = item.ScheduledProcedureStepSequence[0].get("ScheduledProcedureStepDescription", "CT")
        series.SeriesInstanceUID, series.SeriesDescription = generate_uid(), "Synthetic series (console simulator)"
        series.RetrieveAETitle = ""
        series.ReferencedImageSequence = series.ReferencedNonImageCompositeSOPInstanceSequence = []
        ds.PerformedSeriesSequence = [series]
    else:
        reason = Dataset()  # CID 9300 "Equipment failure" is the common code; this demo uses its own scheme
        reason.CodeValue, reason.CodingSchemeDesignator, reason.CodeMeaning = "DISC", "99SMARTCT", "Stopped at console"
        ds.PerformedProcedureStepDiscontinuationReasonCodeSequence = [reason]
    return ds


class Console:
    def __init__(self, station: str, host: str, port: int, called: str) -> None:
        self.station, self.host, self.port, self.called = station, host, port, called
        self.ae = AE(ae_title=station)
        self.ae.add_requested_context(ModalityWorklistInformationFind)
        self.ae.add_requested_context(ModalityPerformedProcedureStep)

    def _assoc(self):  # noqa: ANN202
        assoc = self.ae.associate(self.host, self.port, ae_title=self.called)
        if not assoc.is_established:
            raise SystemExit(f"cannot associate with {self.called}@{self.host}:{self.port} as {self.station} "
                             "(gateway off, wrong port, or this AE title is not allowed)")
        return assoc

    def worklist(self) -> list[Dataset]:
        assoc = self._assoc()
        try:
            items = []
            for status, ds in assoc.send_c_find(worklist_query(self.station), ModalityWorklistInformationFind):
                if status and status.Status in (0xFF00, 0xFF01):
                    items.append(ds)
                elif status and status.Status != 0x0000:
                    raise SystemExit(f"C-FIND failed: 0x{status.Status:04X}")
            return items
        finally:
            assoc.release()

    def report(self, uid: str, ds: Dataset, *, create: bool) -> None:
        assoc = self._assoc()
        try:
            send = assoc.send_n_create if create else assoc.send_n_set
            status, _ = send(ds, ModalityPerformedProcedureStep, uid)
            if not status or status.Status != 0x0000:
                code = f"0x{status.Status:04X}" if status else "no response"
                raise SystemExit(f"MPPS {'N-CREATE' if create else 'N-SET'} failed: {code} "
                                 f"{status.get('ErrorComment', '') if status else ''}")
        finally:
            assoc.release()


def switch_room(api: str, station: str) -> None:
    import httpx

    password = os.environ.get("SMARTCT_DEMO_PASSWORD", "SmartCT-demo-2026")
    with httpx.Client(timeout=20) as http:
        r = http.post(f"{api}/api/v1/auth/login", json={"username": "radtech", "password": password})
        r.raise_for_status()
        auth = {"authorization": f"Bearer {r.json()['access_token']}"}
        rooms = http.get(f"{api}/api/v1/dicom/status", headers=auth).json()["rooms"]
        room = next((m for m in rooms if m["ae_title"] == station), None)
        if room is None:
            raise SystemExit(f"no room has AE title {station}: {[m['ae_title'] for m in rooms]}")
        r = http.put(f"{api}/api/v1/machines/{room['id']}/progress-source", json={"source": "modality"}, headers=auth)
        r.raise_for_status()
        print(f"{room['id']} ({station}) now driven by its scanner")
        # A simulated patient already in the room finishes first, as a radiographer would wait for them to leave.
        for i in range(240):
            room = next(m for m in http.get(f"{api}/api/v1/dicom/status", headers=auth).json()["rooms"]
                        if m["ae_title"] == station)
            if room["occupied_by"] is None or room["occupied_by"]["source"] == "modality":
                return
            if i == 0:
                print(f"waiting for the simulated patient (exam {room['occupied_by']['exam_id']}) to leave {room['id']}")
            time.sleep(1)
        raise SystemExit(f"{room['id']} is still occupied by a simulated patient")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ae", default="CT2", help="this console's AE title (= the room's station AE title)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=11112)
    ap.add_argument("--called-ae", default="SMARTCT", help="the gateway's AE title")
    ap.add_argument("--api", help="Smart CT Flow API base URL, needed for --switch")
    ap.add_argument("--switch", action="store_true", help="hand the room to its scanner first (REST API)")
    ap.add_argument("--scans", type=int, default=1, help="patients to scan")
    ap.add_argument("--scan-seconds", type=float, default=20.0, help="real seconds between IN PROGRESS and the end")
    ap.add_argument("--pause", type=float, default=5.0, help="real seconds between patients")
    ap.add_argument("--discontinue", type=int, action="append", default=[], metavar="N",
                    help="report the N-th scan (1-based) as DISCONTINUED instead of COMPLETED; repeatable")
    ap.add_argument("--lose-end", type=int, action="append", default=[], metavar="N",
                    help="never report the end of the N-th scan (a lost COMPLETED): the room stays busy until staff "
                         "press Room free; repeatable")
    a = ap.parse_args()
    if a.switch:
        if not a.api:
            ap.error("--switch needs --api")
        switch_room(a.api, a.ae)
    console = Console(a.ae, a.host, a.port, a.called_ae)
    for n in range(1, a.scans + 1):
        items = console.worklist()
        print(f"worklist for {a.ae}: {len(items)} item(s)")
        for it in items[:5]:
            sps = it.ScheduledProcedureStepSequence[0]
            print(f"  {sps.ScheduledProcedureStepStartTime[:4]}  {it.AccessionNumber:<14} {it.PatientID:<12} "
                  f"{sps.ScheduledProcedureStepStatus:<9} {it.RequestedProcedurePriority:<7} "
                  f"{sps.ScheduledProcedureStepDescription}")
        pick = next((it for st in PICK_ORDER for it in items
                     if it.ScheduledProcedureStepSequence[0].ScheduledProcedureStepStatus == st), None)
        if pick is None:
            print("nothing to scan")
            return 0
        uid = generate_uid()
        console.report(uid, in_progress(pick, a.ae, datetime.now()), create=True)
        print(f"[{n}] IN PROGRESS  {pick.AccessionNumber} ({pick.PatientID})  MPPS {uid}")
        time.sleep(a.scan_seconds)
        if n in a.lose_end:
            print(f"[{n}] (end not reported) {pick.AccessionNumber}: the room stays busy until staff press Room free")
            return 0  # the console moves on no further: a next IN PROGRESS would close the room by itself
        status = "DISCONTINUED" if n in a.discontinue else "COMPLETED"
        console.report(uid, final(status, pick, datetime.now()), create=False)
        print(f"[{n}] {status:<12} {pick.AccessionNumber}")
        if n < a.scans:
            time.sleep(a.pause)
    return 0


if __name__ == "__main__":
    sys.exit(main())
