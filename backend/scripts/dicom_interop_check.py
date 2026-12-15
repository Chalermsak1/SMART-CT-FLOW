"""DICOM interoperability check against independent open-source toolkits: dcm4che and dcmtk.

Smart CT Flow's gateway is driven by tools it shares no code with, and every result is checked against the REST API:

  Verification   dcm4che (mppsscu, no files) and dcmtk echoscu: C-ECHO succeeds for an allowed AE title;
                 an AE title not on the allow-list is rejected at association.
  Worklist       dcm4che findscu -M MWL with its full default key set, and dcmtk findscu -W: the matches equal the
                 API's console worklist for that station, carry the pseudonym only, and honour a time-range key.
  MPPS           dcm4che mppsscu from a synthetic CT image: N-CREATE IN PROGRESS then N-SET COMPLETED moves the exam
                 out of the worklist; --dc (DISCONTINUED) puts it back; re-sending an existing step is refused (0111H).

The simulation is paused for the run so the API and the toolkits see the same state, and resumed afterwards if it
was running. The room under test is handed to its scanner and back. Synthetic data only. Passing this check means
the gateway speaks standard DICOM with these toolkits; it has not been tested with a real CT scanner.

    docker pull --platform linux/amd64 dcm4che/dcm4che-tools:latest
    printf 'FROM debian:bookworm-slim\\nRUN apt-get update && apt-get install -y --no-install-recommends dcmtk\\n' \\
        | docker build -t smartct-dcmtk:local -
    SMARTCT_DICOM_ENABLED=true uvicorn app.main:app --port 18110      # gateway on 127.0.0.1:11112
    python scripts/dicom_interop_check.py --api http://127.0.0.1:18110
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import httpx
import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

DCM4CHE = ["docker", "run", "--rm", "--platform", "linux/amd64"]
DCM4CHE_IMAGE = "dcm4che/dcm4che-tools:latest"
DCMTK_IMAGE = "smartct-dcmtk:local"


class Check:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def __call__(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append((name, bool(ok), detail))
        print(f"{'PASS' if ok else 'FAIL'}  {name}{'  — ' + detail if detail else ''}", flush=True)
        return bool(ok)


def sh(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


class Api:
    def __init__(self, base: str, password: str) -> None:
        self.base, self.http = base.rstrip("/") + "/api/v1", httpx.Client(timeout=30)
        self.auth = {u: self._login(u, password) for u in ("admin", "radtech")}

    def _login(self, user: str, password: str) -> dict:
        r = self.http.post(f"{self.base}/auth/login", json={"username": user, "password": password})
        r.raise_for_status()
        return {"authorization": f"Bearer {r.json()['access_token']}"}

    def get(self, path: str, user: str = "radtech", **params):  # noqa: ANN201
        r = self.http.get(f"{self.base}/{path}", headers=self.auth[user], params=params)
        r.raise_for_status()
        return r.json()

    def send(self, method: str, path: str, user: str = "admin", body: dict | None = None):  # noqa: ANN201
        r = self.http.request(method, f"{self.base}/{path}", headers=self.auth[user], json=body)
        r.raise_for_status()
        return r.json()


# --- dcm4che / dcmtk runners -----------------------------------------------------------------------------------
def dcm4che(work: Path, *args: str) -> subprocess.CompletedProcess:
    return sh([*DCM4CHE, "-v", f"{work}:/work", DCM4CHE_IMAGE, *args])


def dcmtk(work: Path, *args: str) -> subprocess.CompletedProcess:
    return sh(["docker", "run", "--rm", "-v", f"{work}:/work", DCMTK_IMAGE, *args])


def xml_matches(folder: Path) -> list[dict]:
    """dcm4che findscu -X output (PS3.19 Native DICOM Model) → flat dicts (first item of each sequence nested)."""
    def read(el: ET.Element) -> dict:
        out: dict = {}
        for a in el.findall("DicomAttribute"):
            items = a.findall("Item")
            if a.get("vr") == "SQ":
                out[a.get("keyword")] = [read(i) for i in items]
                continue
            vals = [v.text or "" for v in a.findall("Value")]
            vals += [p.findtext("Alphabetic/FamilyName") or "" for p in a.findall("PersonName")]
            out[a.get("keyword")] = vals[0] if vals else ""
        return out
    return [read(ET.parse(f).getroot()) for f in sorted(folder.glob("*.xml"), key=lambda p: int(p.stem.split("-")[-1]))]


def synthetic_image(item: dict, folder: Path) -> Path:
    """A tiny synthetic CT image for one worklist item, as a scanner would produce: mppsscu derives MPPS from it."""
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID, meta.MediaStorageSOPInstanceUID = CTImageStorage, generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = Dataset()
    ds.file_meta = meta
    ds.SpecificCharacterSet = "ISO_IR 192"
    ds.SOPClassUID, ds.SOPInstanceUID = CTImageStorage, meta.MediaStorageSOPInstanceUID
    ds.PatientName = ds.PatientID = item["PatientID"]
    ds.PatientSex = item.get("PatientSex", "")
    ds.StudyInstanceUID, ds.SeriesInstanceUID = item["StudyInstanceUID"], generate_uid()
    ds.AccessionNumber, ds.Modality, ds.StudyID, ds.SeriesNumber, ds.InstanceNumber = item["AccessionNumber"], "CT", "1", 1, 1
    now = datetime.now()
    ds.StudyDate = ds.SeriesDate = ds.ContentDate = now.strftime("%Y%m%d")
    ds.StudyTime = ds.SeriesTime = ds.ContentTime = now.strftime("%H%M%S")
    ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    req = Dataset()
    sps = item["ScheduledProcedureStepSequence"][0]
    req.ScheduledProcedureStepID, req.RequestedProcedureID = sps["ScheduledProcedureStepID"], item["RequestedProcedureID"]
    ds.RequestAttributesSequence = [req]
    ds.SamplesPerPixel, ds.PhotometricInterpretation, ds.Rows, ds.Columns = 1, "MONOCHROME2", 8, 8
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 12, 11, 0
    ds.RescaleIntercept, ds.RescaleSlope = -1024, 1
    ds.PixelData = bytes(8 * 8 * 2)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "ct.dcm"
    pydicom.dcmwrite(path, ds, enforce_file_format=True)
    return path


# --- the run ---------------------------------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--api", required=True, help="Smart CT Flow API base URL")
    ap.add_argument("--dicom-host", default="host.docker.internal", help="gateway host as seen from a container")
    ap.add_argument("--dicom-port", type=int, default=11112)
    ap.add_argument("--called-ae", default="SMARTCT")
    ap.add_argument("--station", default="CT1", help="the room's station AE title used as the calling console")
    a = ap.parse_args()
    api = Api(a.api, os.environ.get("SMARTCT_DEMO_PASSWORD", "SmartCT-demo-2026"))
    check = Check()
    target = f"{a.called_ae}@{a.dicom_host}:{a.dicom_port}"
    st = api.get("dicom/status")
    if not check("gateway enabled and listening", st["enabled"] and st["listening"], st.get("error") or ""):
        return 1
    room = next(r for r in st["rooms"] if r["ae_title"] == a.station)
    was_running = api.get("simulation/state").get("running")
    api.send("POST", "simulation/pause")
    switched = False
    work = Path(tempfile.mkdtemp(prefix="smartct-dicom-"))
    try:
        # Verification + allow-list -------------------------------------------------------------------------
        r = dcm4che(work, "mppsscu", "-b", a.station, "-c", target)
        check("dcm4che C-ECHO", r.returncode == 0 and "C-ECHO-RSP" in r.stdout + r.stderr and "status=0H" in r.stdout + r.stderr)
        r = dcmtk(work, "echoscu", "-aet", a.station, "-aec", a.called_ae, a.dicom_host, str(a.dicom_port))
        check("dcmtk echoscu", r.returncode == 0, r.stderr.strip()[-120:])
        r = dcmtk(work, "echoscu", "-aet", "INTRUDER", "-aec", a.called_ae, a.dicom_host, str(a.dicom_port))
        check("unknown calling AE title rejected", r.returncode != 0 and "Rejected" in r.stdout + r.stderr,
              (r.stdout + r.stderr).strip().splitlines()[-1][:120] if (r.stdout + r.stderr).strip() else "")

        # Hand the room to its scanner; let a simulated patient already inside finish --------------------------
        api.send("PUT", f"machines/{room['id']}/progress-source", "radtech", {"source": "modality"})
        switched = True
        for _ in range(40):
            occ = next(x for x in api.get("dicom/status")["rooms"] if x["id"] == room["id"])["occupied_by"]
            if occ is None:
                break
            api.send("POST", "simulation/advance", body={"minutes": 5})
        expected = api.get("dicom/worklist", station=a.station)
        check(f"API worklist for {a.station} has items", len(expected) >= 3, f"{len(expected)} items")
        want = [w["accession"] for w in expected]

        # Worklist: dcm4che --------------------------------------------------------------------------------
        out = work / "dcm4che-mwl"
        out.mkdir()
        r = dcm4che(work, "findscu", "-b", a.station, "-c", target, "-M", "MWL",
                    "-m", f"ScheduledProcedureStepSequence.ScheduledStationAETitle={a.station}",
                    "--out-dir", "/work/dcm4che-mwl", "--out-file", "m-###.xml", "-X",
                    "/opt/dcm4che/etc/findscu/mwl.xml")
        got = xml_matches(out)
        check("dcm4che findscu MWL: same exams, same order as the API", [g["AccessionNumber"] for g in got] == want,
              f"{len(got)} matches")
        sps = [g["ScheduledProcedureStepSequence"][0] for g in got]
        check("dcm4che: pseudonym only (PatientName = PatientID), issuer SMARTCT",
              all(g["PatientName"] == g["PatientID"] and g["IssuerOfPatientID"] == "SMARTCT" for g in got))
        check("dcm4che: station, SPS status and protocol code returned",
              all(s["ScheduledStationAETitle"] == a.station and s["ScheduledProcedureStepStatus"] in
                  ("SCHEDULED", "ARRIVED", "READY") and s["ScheduledProtocolCodeSequence"]
                  and s["ScheduledProtocolCodeSequence"][0]["CodingSchemeDesignator"] == "99SMARTCT" for s in sps))

        # Worklist: dcmtk, plus a time-range key ------------------------------------------------------------
        def dcmtk_find(folder: str, *keys: str) -> list[Dataset]:
            (work / folder).mkdir()
            sq = "ScheduledProcedureStepSequence[0]"
            r = dcmtk(work, "findscu", "-W", "-aet", a.station, "-aec", a.called_ae, a.dicom_host, str(a.dicom_port),
                      "-k", f"{sq}.ScheduledStationAETitle={a.station}", "-k", f"{sq}.ScheduledProcedureStepStartDate",
                      "-k", f"{sq}.ScheduledProcedureStepStatus", "-k", "AccessionNumber", "-k", "PatientID",
                      "-k", "PatientName", "-k", "StudyInstanceUID", *keys, "-X", "-od", f"/work/{folder}")
            if r.returncode != 0:
                print(r.stderr[-400:])
            return [pydicom.dcmread(f) for f in sorted((work / folder).glob("rsp*.dcm"))]
        all_items = dcmtk_find("dcmtk-all", "-k", "ScheduledProcedureStepSequence[0].ScheduledProcedureStepStartTime")
        check("dcmtk findscu -W: same exams as the API", sorted(d.AccessionNumber for d in all_items) == sorted(want),
              f"{len(all_items)} matches")
        mid = sorted(datetime.fromisoformat(w["start"]).strftime("%H%M%S") for w in expected)[len(expected) // 2]
        later = dcmtk_find("dcmtk-range", "-k", f"ScheduledProcedureStepSequence[0].ScheduledProcedureStepStartTime={mid}-")
        want_later = sorted(w["accession"] for w in expected if datetime.fromisoformat(w["start"]).strftime("%H%M%S") >= mid)
        check(f"dcmtk: time-range key {mid}- matches exactly the later exams",
              sorted(d.AccessionNumber for d in later) == want_later and 0 < len(later) < len(all_items),
              f"{len(later)} of {len(all_items)}")

        # MPPS: dcm4che mppsscu from a synthetic image -------------------------------------------------------
        exam_of = {w["accession"]: w["exam_id"] for w in expected}
        first, second = got[0], got[1]
        ex1, ex2 = exam_of[first["AccessionNumber"]], exam_of[second["AccessionNumber"]]
        synthetic_image(first, work / "mpps1")
        uid1 = generate_uid()
        r = dcm4che(work, "mppsscu", "-b", a.station, "-c", target, "--ppsuid", uid1, "/work/mpps1")
        log = r.stdout + r.stderr
        check("dcm4che mppsscu: N-CREATE and N-SET accepted",
              "N-CREATE-RSP" in log and "N-SET-RSP" in log and log.count("status=0H") >= 2 and "status=1" not in log)
        e1 = api.get(f"examinations/{ex1}")
        steps = [s for s in api.get("dicom/status")["recent_steps"] if s["sop_instance_uid"] == uid1]
        check("MPPS COMPLETED recorded against the exam, room scanned by its scanner",
              steps and steps[0]["status"] == "COMPLETED" and steps[0]["exam_id"] == ex1
              and e1["status"] in ("turnover", "completed") and e1["machine_id"] == room["id"],
              f"exam {e1['accession']} {e1['status']}")
        check("completed exam left the worklist", ex1 not in [w["exam_id"] for w in api.get("dicom/worklist")])
        r = dcm4che(work, "mppsscu", "-b", a.station, "-c", target, "--ppsuid", uid1, "/work/mpps1")
        check("re-sent MPPS refused with 0111H (duplicate SOP instance)", "status=111H" in r.stdout + r.stderr)

        synthetic_image(second, work / "mpps2")
        r = dcm4che(work, "mppsscu", "-b", a.station, "-c", target, "--dc", "/work/mpps2")
        e2 = api.get(f"examinations/{ex2}")
        check("dcm4che mppsscu --dc: DISCONTINUED puts the patient back in the worklist",
              e2["status"] in ("scheduled", "arrived", "preparing", "ready")
              and ex2 in [w["exam_id"] for w in api.get("dicom/worklist")], f"exam {e2['accession']} {e2['status']}")
        msgs = api.get("dicom/status")["recent_messages"]
        check("every DICOM exchange logged", {"DICOM MWL C-FIND", "DICOM MPPS N-CREATE", "DICOM MPPS N-SET"}
              <= {m["kind"] for m in msgs})
    finally:
        if switched:
            for _ in range(10):  # let the estimated turnover close the room before handing it back
                try:
                    api.send("PUT", f"machines/{room['id']}/progress-source", "radtech", {"source": "simulation"})
                    break
                except httpx.HTTPStatusError:
                    api.send("POST", "simulation/advance", body={"minutes": 5})
        if was_running:
            api.send("POST", "simulation/start")
    failed = [n for n, ok, _ in check.rows if not ok]
    print(f"\n{len(check.rows) - len(failed)}/{len(check.rows)} checks passed"
          f"{' — failed: ' + '; '.join(failed) if failed else ''}  (work files: {work})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
