# DICOM: CT scanner integration (Modality Worklist + MPPS)

> **Status.** Implemented and tested with three independent DICOM toolkits (pynetdicom 3.0.4, dcm4che 5.35.1,
> dcmtk 3.6.7). **It has not been tested with a real CT scanner**, and no vendor conformance statement has been
> checked against it. Synthetic, pseudonymised data only. Prototype, not a clinically validated medical device.

## What it does

Smart CT Flow can hand any room from the simulation to the room's real CT console, one room at a time:

| | Simulated room (default) | Scanner-driven room |
|---|---|---|
| Who starts a patient | the simulation calls the next CT-ready patient | the scanner reports **MPPS IN PROGRESS** |
| Scan end | simulated | the scanner reports **MPPS COMPLETED** |
| Room free again | simulated turnover | estimated turnover (the model's P50) after the scan ends, or earlier if the scanner starts the next procedure |
| What the console sees | — | **Modality Worklist**: the approved active schedule for its station, in planned order |

- **Only approved schedules reach a console.** The worklist is built from the active (approved) schedule
  version. Proposals awaiting approval, Shadow Mode results and cancelled exams never appear. If a re-plan or a
  lane-assist move is approved, the next worklist query shows the patient on the new station.
- **An active scan is never interrupted.** MPPS IN PROGRESS opens an active room session, which the scheduler
  treats like any active scan: locked, never moved.
- **The scanner is the ground truth.** A patient the scanner started counts as arrived. If the scanner starts
  another procedure while the previous patient's turnover is still running, that patient is recorded as having
  left at that moment.
- **Discontinued scans go back to staff.** MPPS DISCONTINUED returns the patient to the queue (ready, arrived or
  scheduled, as before) and notifies staff to decide whether to rescan or cancel. Nothing is cancelled
  automatically.
- **Unscheduled scans** (an IN PROGRESS report that matches no order, e.g. a trauma patient scanned before
  registration) are recorded, keep the room busy for planning (assumed 15 min P50 / 25 min P90 until the scanner
  reports the end) and raise a critical notification to reconcile the patient.
- **Room free when the end never comes.** If a scanner starts a procedure and never reports its end (a lost
  COMPLETED, a console restarted mid-scan, an unscheduled procedure left open), the room stays busy in the plan.
  Once it has run 10 minutes past its P90 room time (25 min for an unscheduled procedure), the room card shows
  *Scanner overdue* with the patient and start time, and staff get one notification. A radiographer or admin
  presses **Room free** (`POST /api/v1/machines/{id}/release`, `machines:write`) and says whether the patient was
  scanned (the exam completes) or left unscanned (back to the queue, as for DISCONTINUED). The request names the
  patient the room showed and is refused (409) if the room has changed since. The scanner's step keeps the status
  it reported and is marked released (who, when); a late COMPLETED from the scanner is accepted and changes
  nothing. Because the real end is unknown, a released exam's room time is **not** recorded: it is left out of
  calibration, model training and *Prediction accuracy*. The release is audited and logged.
- **Learning from real durations.** A scanner-driven exam closes its duration prediction like a simulated one,
  so calibration and *Prediction accuracy* include it. Only the scan itself is measured: the room time runs
  from IN PROGRESS (positioning before the console starts the step is not seen) to the estimated room-out, so
  it is partly an estimate.
- **Times.** Events are recorded on the system's clock when the message arrives. The scanner's own start and
  end date/time are stored as reported but not used for timing, because a console clock can be wrong.

## Turning it on

```bash
# backend/.env (or environment)
SMARTCT_DICOM_ENABLED=true
SMARTCT_DICOM_HOST=127.0.0.1          # 0.0.0.0 only if scanners on the network must reach it
SMARTCT_DICOM_PORT=11112
SMARTCT_DICOM_AE_TITLE=SMARTCT
SMARTCT_DICOM_ALLOWED_AETS=CT1,CT2    # calling AE titles allowed in; required when SMARTCT_ENVIRONMENT=production
```

Docker Compose publishes the port on the host's loopback only; set `SMARTCT_DICOM_BIND=0.0.0.0` to accept
scanners from the network. The gateway runs inside the API process, so run **one** API process with it on.

Rooms stay simulated until a radiographer or admin hands one over: the *Drive CT-2 from its scanner* button on
the room card, or `PUT /api/v1/machines/CT-2/progress-source {"source": "modality"}`. The server refuses this
while the gateway is not listening (no scanner could start a patient, so the room would stall), and refuses the
hand-back while the scanner has a procedure IN PROGRESS. A patient already in the room when it is handed over
finishes under the simulation first.

Room ↔ AE title: **CT-1 → `CT1`**, **CT-2 → `CT2`** (`ct_machines.ae_title`). Configure each console with its
own AE title as its station AE title, and `SMARTCT@<host>:11112` as both its worklist and its MPPS provider.

`GET /api/v1/dicom/status` shows the gateway, each room's source and occupant, recent MPPS steps and recent
DICOM messages; `GET /api/v1/dicom/worklist?station=CT2` shows exactly what that console's worklist contains.

### Demo without a scanner

`backend/scripts/ct_console_sim.py` behaves like a CT console, over DICOM only: it queries its worklist,
reports IN PROGRESS for the next patient (READY first, then ARRIVED, then SCHEDULED), waits, and reports
COMPLETED (or DISCONTINUED with `--discontinue N`, or nothing with `--lose-end N`: a lost report, for
**Room free**).

```bash
python scripts/ct_console_sim.py --ae CT2 --api http://localhost:8000 --switch --scans 3 --scan-seconds 20
```

## Conformance summary

### Application entity and association

| | |
|---|---|
| AE title | `SMARTCT` (configurable) |
| Port | 11112 (configurable), bound to 127.0.0.1 by default |
| Calling AE titles | only those in `SMARTCT_DICOM_ALLOWED_AETS`; others are rejected at association ("calling AE title not recognised"). Empty list = any caller (not allowed in production) |
| Called AE title | not checked |
| Security | no TLS and no user identity negotiation: keep the port on a protected network segment |
| Transfer syntaxes | Implicit VR Little Endian, Explicit VR Little Endian, Deflated Explicit VR Little Endian, Explicit VR Big Endian |
| Limits | 10 simultaneous associations; max PDU 16,382 bytes; ACSE / DIMSE timeouts 30 s (pynetdicom defaults) |

### SOP classes (all as SCP)

| SOP class | UID |
|---|---|
| Verification | 1.2.840.10008.1.1 |
| Modality Worklist Information Model – FIND | 1.2.840.10008.5.1.4.31 |
| Modality Performed Procedure Step | 1.2.840.10008.3.1.2.3.3 |

### Modality Worklist (C-FIND)

Each item returned is one scheduled CT exam:

| Attribute | Value |
|---|---|
| Specific Character Set (0008,0005) | `ISO_IR 192` (UTF-8) |
| Patient's Name (0010,0010), Patient ID (0010,0020) | the **pseudonym** (e.g. `PX-C6RA`); no real name exists in the system |
| Issuer of Patient ID (0010,0021) | `SMARTCT` |
| Patient's Sex (0010,0040), Patient's Weight (0010,1030) | synthetic values; sex is M, F or O, and empty when unknown |
| Patient Comments (0010,4000) | "SYNTHETIC demo data - not a real patient (Smart CT Flow prototype)" |
| Accession Number (0008,0050) | exam accession |
| Study Instance UID (0020,000D) | `2.25.<UUID-derived integer>`, stable per accession |
| Requested Procedure ID (0040,1001), Description (0032,1060) | accession; protocol name |
| Requested Procedure Priority (0040,1003) | `STAT` (emergency or priority 1), `HIGH` (priority 2), `ROUTINE` |
| Requested Contrast Agent (0032,1070) | "IV contrast" when the protocol uses contrast |
| Scheduled Procedure Step Sequence (0040,0100), one item | Modality `CT`; Scheduled Station AE Title = the room's AE title; start date/time = planned start in the hospital time zone, on the **simulated service day**; SPS ID `S<accession>`; description; SPS Status `SCHEDULED` / `ARRIVED` (arrived or in prep) / `READY` (CT-ready); Scheduled Protocol Code Sequence with the protocol code in the local scheme `99SMARTCT` |

Matching (PS3.4 C.2.2.2), on any attribute above, including inside the SPS sequence:

- empty value (or `*`): universal match;
- single value: exact match; `*` and `?` wildcards on text VRs (case-sensitive, PN included);
- DA / TM range: `A-B`, `A-` and `-B`, compared at the precision given;
- UI: one exact UID (lists of UIDs are not supported);
- sequence key with one item: the item's keys must match a held item; a sequence key with **zero items** is a
  universal match and returns the whole sequence (dcm4che's default MWL key set asks this way for the
  Scheduled Protocol Code Sequence).

Only requested attributes are returned; requested attributes the system does not hold come back empty. A
C-CANCEL is honoured between items. Not supported: fuzzy person-name matching, combined date-time matching,
relational queries.

### Modality Performed Procedure Step (N-CREATE / N-SET)

N-CREATE must carry **Performed Procedure Step Status = IN PROGRESS** and a **Scheduled Step Attributes
Sequence**. The room is found by Performed Station AE Title (or, if empty, the calling AE title); the exam by
the first item's Accession Number, then its Study Instance UID, within the current service day. One accession
per step: grouped procedures (several requested procedures under one step) are matched to the first item only.

N-SET with status **COMPLETED** or **DISCONTINUED** ends the step. Other N-SETs on an IN PROGRESS step are
accepted without a state change; the performed series, dose and other attributes are not stored.

| Status | When |
|---|---|
| 0000 Success | |
| 0110 Processing failure | unknown station AE title; room not handed to its scanner; exam already started, completed or cancelled; unexpected server error (logged) |
| 0110 + Error ID A710 | N-SET on a step that is already COMPLETED or DISCONTINUED |
| 0111 Duplicate SOP instance | N-CREATE for an existing step UID |
| 0112 No such object instance | N-SET for an unknown step UID |
| 0106 Invalid attribute value | status other than IN PROGRESS on N-CREATE, or not a defined value on N-SET |
| 0120 Missing attribute | no status, or no Scheduled Step Attributes Sequence |

Every C-FIND, N-CREATE and N-SET is logged (`integration_messages`, kind `DICOM …`) with its calling AE
title, validity and error status. **Patient identity attributes** (name, birth date and others from the PS3.15
basic profile) are **removed** before logging, because a console may add a typed-in name.

## How it was tested

| Check | Result |
|---|---|
| `pytest` unit tests (`app/tests/test_dicom.py`): UIDs, item encoding round-trip, matching rules, response reduction, MPPS parsing and state machine | 20 passed |
| `pytest` workflow tests (`test_dicom_workflow.py`): worklist = approved schedule only (an emergency proposal is not listed until approved), room hand-over and permissions, MPPS drives the room, the active scan stays protected in the scheduler, next procedure closes a room in turnover, DIMSE error codes, unscheduled scan keeps the room busy and blocks the hand-back, discontinued scan returns to staff, status API, production allow-list rule | 9 passed |
| `pytest` network tests (`test_dicom_network.py`): pynetdicom SCU over TCP — C-ECHO, MWL C-FIND, MPPS N-CREATE / N-SET / A710, identity removed from logs, unknown AE rejected, no hand-over without a gateway, unexpected failure answered with 0110 and logged | 4 passed |
| `scripts/dicom_interop_check.py` against a live server: **dcm4che 5.35.1** `findscu -M MWL` with its full default key set and `mppsscu` (COMPLETED, `--dc` DISCONTINUED, duplicate UID → 0111H, C-ECHO); **dcmtk 3.6.7** `echoscu`, `findscu -W` including a time-range key, unknown AE title → association rejected. Every result compared with the REST API | 16 / 16 checks passed |
| `pytest` room-release tests (`test_room_release.py`): an open scan is offered for release and flagged once overdue (one notification), only `machines:write` may release, a release naming the wrong patient is refused, "scanned" completes the exam without a measured duration and keeps the scanner's status, a late COMPLETED changes nothing, "not scanned" returns the patient to the worklist, an unscheduled procedure frees the room, a simulated room cannot be released | 4 passed |
| `scripts/ct_console_sim.py` against a live server: 3 patients through CT-2 (one discontinued and rescanned) | worked end to end |
| `ct_console_sim.py --lose-end 1` against a live server, then 60 simulated minutes and **Room free** in the browser: *Scanner overdue* and the notification appeared, the release completed the exam with no recorded room time and an audit entry | worked end to end |

dcm4che's image is amd64-only; on Apple Silicon it ran under emulation (`--platform linux/amd64`). dcmtk came
from Debian bookworm's package in a local image (`smartct-dcmtk:local`, build line in the script's docstring).

## Limits

- **No real scanner.** Vendor consoles differ: station AE configuration, the keys they query, when they send
  MPPS, grouped procedures, and how they handle errors. A site test with each scanner is required.
- **Room-out is estimated.** MPPS has no "patient left the room" event; the turnover is the model's P50, or
  ends when the scanner starts the next procedure.
- **No images.** No C-STORE, storage commitment, dose structured reports or PACS; orders come from Smart CT
  Flow itself, not from a RIS or HL7 v2 feed.
- **Network security** is an AE-title allow-list and loopback binding only (no TLS).
- **Service day.** Worklist dates are the simulation's service day; a console that filters by its own calendar
  date sees nothing when the two differ.
- **Room free relies on staff.** Nothing frees a room automatically: a scanner that stops reporting keeps it
  busy until someone presses **Room free**, and the overdue warning only appears 10 minutes after the P90.
