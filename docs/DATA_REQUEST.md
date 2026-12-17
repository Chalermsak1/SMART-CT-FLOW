# Data request: what we would ask a hospital for, and why

> **Status: draft, 17 Dec 2026.** No hospital data has been requested, received or processed. Everything in the
> repository is synthetic or from the public datasets in [DATA_SOURCES.md](DATA_SOURCES.md). This page is the
> request we would make for the retrospective step in [INTENDED_USE.md](INTENDED_USE.md#before-any-use-with-real-patients):
> checking the predictions and plans against a department's own past days before any silent or live use.

## What the data would answer

| Question | Dataset | Tool today |
|---|---|---|
| How far are the room-time predictions from the department's own room times, and do the P80/P90 ranges hold? | D1 | Built: the room-time import checks on the later 30% ([HOSPITAL_FIT.md §6](HOSPITAL_FIT.md#6-tune-predictions-with-your-own-room-times)) |
| Where do emergencies lose time between the door and the scan, and how long is door-to-CT now? | D2 | Built: `scripts/mine_event_log.py` reads an event log (CSV or XES) |
| On real days, what would the planner have proposed, and would waits, overtime and displaced patients have been better or worse than what happened? | D3, D5 | **Not built.** The digital twin replays synthetic days only |
| How wrong are transfer arrival estimates, and what range would hold 80% / 90% of the time? | D4 | **Not built.** The ETA model has no calibration step (hazard log A-02) |
| What does the department's set-up look like: rooms, hours, readiness rules, targets? | D6 | Partly built: department and room settings; no staffing pattern |

Each "not built" row is work before the request is worth making for that dataset.

## The datasets

Minimum fields only. Every row carries a **study key** made by the hospital (random, different in every dataset
unless the hospital decides to link them), never a hospital number.

**D1. CT room times.** One row per completed CT examination, 6–12 months.
`date`, `protocol`, `contrast`, `room_minutes` (room-in to room-out); optional `time`, `machine`, `category`
(OPD / IPD / ER / transfer), `mobility`, `weight_kg`. This is exactly the import format:
`GET /api/v1/ai/calibration-import/template`. At least 400 rows, so the later 30% (120 rows) checks P90 coverage
to about ±5 points; per-room and per-hour checks need more.

**D2. Emergency CT pathway.** One event per row (`case`, `activity`, `timestamp`), for every emergency CT over
the same period. Activities, where the department records them: pre-alert received (with its source: ED, 1669
ambulance, referral), ED arrival, CT requested, IV line placed, eGFR result available, CT team called, room-in,
scan start, room-out. Per case: pathway (stroke fast-track, trauma, pulmonary embolism, acute abdomen, other) and
the room used. No diagnosis, findings or outcome.

**D3. Booked lists and what happened.** One row per booked examination: service date, booked time, category,
protocol, contrast, priority, arrival time, room-in, room-out, room, and whether it was cancelled or a no-show.

**D4. Inter-hospital transfers.** One row per transfer to CT: referral call time, planned and actual departure,
the arrival time given, actual arrival, origin hospital as a code, distance band, room-in.

**D5. Room downtime.** Room, start, end, reason category (fault, maintenance, cleaning, other).

**D6. Department set-up.** Rooms, opening hours, staffing pattern by hour, protocols, readiness rules and
targets. Not personal data.

## What we would not ask for

Names, hospital numbers (HN, AN, MRN), national ID or passport numbers, dates of birth (an age band at most),
addresses, phone numbers, accession numbers or study UIDs, images, reports, free-text clinical notes, diagnoses
and outcomes. The room-time import refuses a file with a column that looks like an identifier (hospital
numbers, names, ID numbers, birth date, address, phone, e-mail, accession number, study UID) before reading a
row, and names the column, never its values
([HOSPITAL_FIT.md §6](HOSPITAL_FIT.md#6-tune-predictions-with-your-own-room-times)).

## Protecting the data

- **Pseudonymised data is still personal data.** Under the PDPA B.E. 2562 health data is sensitive personal data,
  and processing needs a lawful basis with safeguards. The hospital decides the basis with its data protection
  officer, normally after an ethics committee approves the study and a data-protection impact assessment is done.
- **Preferably, the data never leaves the hospital.** The analyses run on a hospital machine; only aggregates
  leave: per-protocol factors, error and coverage figures, stage durations, and the study report. The room-time
  import already works this way: it keeps the aggregates and stores no rows.
- **If rows must leave the hospital:** a data-sharing agreement; dates moved by one secret offset per dataset,
  kept by the hospital (times of day and intervals unchanged); the key-to-patient mapping stays in the hospital;
  encrypted transfer; access limited to named people; deletion on a set date, with confirmation.
- **Small numbers.** Rare combinations (one transfer from one hospital on one day) can identify a person.
  Results are reported in aggregate, with small cells merged.

## What the hospital would get

A report of each check, with the code version that produced it: prediction error and range coverage per
protocol, room and time of day; door-to-CT by stage against the department's targets; and, once the replay tool
exists, what the planner would have proposed on real days, including where it would have been worse. The
success criteria are agreed with the hospital **before** the data is analysed, so the result cannot be tuned to
look good. The report would follow TRIPOD+AI for the predictions.

## Who would need to agree

The data owner (head of radiology), the hospital's data protection officer, its ethics committee, its IT
security lead, and, before any later silent or live step, the clinical safety officers named in the
[hazard log](HAZARD_LOG.md).
