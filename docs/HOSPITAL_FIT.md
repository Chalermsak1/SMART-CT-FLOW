# Fitting Smart CT Flow to a hospital

What a department changes to make the prototype work the way it does. The features below answer three needs
behind most lost minutes in emergency CT: the CT team hears about a patient only at the door, the patient
arrives without an IV line or a contrast safety screen, and nobody sees how today compares with the target.
They run on the server (live mode); the offline demo does not have them.

Everything here uses synthetic, pseudonymised data. Clinical priorities and every schedule change still need an
authorised person's approval, an active scan is never interrupted, and this is not a clinically validated
medical device. No ambulance, GPS, HIS or EMS system is connected: a pre-alert is typed in by staff.

## 1. Pre-arrival alerts

Staff register an emergency before it arrives, with where the alert came from and when the patient is expected:

| Field | Values |
|---|---|
| Source | ED door (now), ambulance crew (1669), referring hospital |
| Expected arrival | in 1–180 minutes (`eta_min`); a door time in the future also needs a pre-alert source |
| What is known of CT readiness | IV line in place, contrast safety screen done, kidney function (eGFR) result available |

**Inject Emergency** → *Pre-alert (on the way)* in the Live Orchestrator; or `POST /api/v1/emergencies` with
`eta_min` and `source`.

- **Routing for the arrival time.** The routing analysis and the optimiser plan for the announced arrival,
  not for "now". CT staff who are not on site are called in while the patient travels (the call-in overlaps the
  journey instead of following the arrival).
- **The room is held only after approval.** As for any emergency, the proposal needs a radiologist or chief
  radiographer to approve it. Once approved, the exam is booked on the room for the expected arrival and the
  CT team gets a briefing notification: *"ER-005 Code Stroke: CT-2 held — arriving ~13:57"*.
- **ETA changes and arrival.** *ETA +5 min* (`POST /emergencies/{id}/eta`) moves the expected arrival and
  re-previews an unapproved routing. *Arrived* (`POST /emergencies/{id}/arrived`) records the actual arrival;
  door-to-CT is measured from it, never from the announced time. In the simulation the patient arrives at the ETA
  plus a synthetic error (normal, mean +1 min, SD 1 + 12% of the ETA), so ETAs are wrong as they are in practice.
- **Stand-down.** If the patient will not come (`POST /emergencies/{id}/stand-down`, reason required), the case
  and exam are cancelled, the held room is released, any open routing proposal expires and staff are notified.
  Refused once the patient is in the room. Stood-down alerts are not counted in today's targets.

Register, ETA, arrival and stand-down need `emergency:create` (ER staff, radiographer, radiologist, admin).
Everything is audited and appears in the event log.

## 2. CT-readiness checklist

Each emergency carries the work that must be done before it can go to CT, as ED tasks:

| Item | Needed when | Who reports it |
|---|---|---|
| Contrast safety screen | contrast study, screen not yet done | ER staff, nurse, radiographer (`emergency:create` or `prep:update`) |
| Kidney function (eGFR) | contrast study, no recent result, **and** the pathway waits for it | same; a radiologist or admin may **waive** the wait, with a reason |
| IV line | contrast study, no line in place | same |
| Transport to CT | always; starts only after the routing is approved | automatic |

Which pathways wait for kidney function is a **demonstration protocol setting**, not a clinical rule: here
pulmonary embolism and acute abdomen wait for eGFR; stroke and major trauma do not (they are scanned without
waiting, as many stroke pathways do). A department sets its own protocol.

- Readiness work runs while the routing awaits approval; only the transport waits for it.
- Pending readiness minutes are part of when the patient can be in the room: the routing analysis, the
  optimiser and the room hold all use them, so a room is not held empty for a patient who still needs an IV line.
- Items can be reported done before arrival (the crew placed the line on the way): the board then shows them
  as done and the room is held for the earlier time.
- When the room is held and the patient becomes ready, the patient goes in before routine patients who became
  ready in the same minute.

API: `POST /api/v1/emergencies/{id}/readiness/{screening|lab_egfr|iv_cannulation}` with
`{"action": "done"}` or `{"action": "waive", "note": "…"}` (waiver: `lab_egfr` only, `exams:priority`).

## 3. Emergency board and targets

The **Emergency board** in the Live Orchestrator lists today's emergencies: source (ED door / pre-alert ·
ambulance / pre-alert · referral), the room held and an ETA countdown, the readiness checklist with its actions,
predicted door-to-CT against the target, and *Arrived*, *ETA +5 min* and *Stand down*. Earlier cases show
whether they met the target.

Above it, the **target strip** (also `kpis.targets` in `GET /queue/snapshot`):

- door-to-CT within the target (default 25 min) — count met / scanned, and the median;
- CT within the service window of arrival (default 60 min);
- how many emergencies were announced before arrival;
- waiting cases predicted to miss the target.

The defaults are those used in Thai and international stroke fast-track guidance; they are settings, not
claims about any hospital's performance.

## 4. Opening hours and emergency targets

**AI Predictor → Fit to your hospital → Opening hours and emergency targets**, or
`GET / PUT /api/v1/department/settings`. Changing them needs `department:settings` (radiologist, admin); every
signed-in role can read them. Each change is versioned (a stale version is refused with 409) and audited.

| Setting | Default | What uses it |
|---|---|---|
| Opens | 08:00 | utilisation KPI (measured from opening); a new synthetic day is booked from it |
| Closes | 20:00 | the planner counts work after closing as overtime (re-optimisation, emergency routing plans, Shadow Mode, smart batching, plan metrics); a new day is booked to end 30 min before it |
| Door-to-CT target | 25 min | emergency board and target strip |
| CT within | 60 min of arrival | target strip |

Not affected: the simulated benefit study (`docs/BENEFIT.md`) and the digital twin keep the 08:00–20:00
demonstration hours; synthetic emergencies and transfer requests keep their daytime arrival windows; the
active schedule changes only when a re-optimisation is approved.

## 5. Rooms

**Fit to your hospital → Rooms**, or `PUT /api/v1/machines/{id}/settings` with the room's `row_version`
(`machines:write`: radiographer, admin). Versioned, audited, logged, and kept across day resets.

| Setting | Range | What it changes |
|---|---|---|
| ED to room (min) | 0–30 | when an emergency can be in this room; ED transport task |
| CT staff on site | yes / no | if no, an emergency's routing adds the call-in time (3 min), which a pre-alert overlaps with the journey |
| Injector priming (min) | 0–10 | set-up before a contrast scan |
| Weight limit (kg) | 80–350 | which patients this table can take |
| ICU patients | yes / no | whether ventilated / ICU patients can be scanned here |

Emergency routing and the next re-optimisation read them; the active schedule is unchanged until a
re-optimisation is approved.

**Not supported: adding or removing a CT room.** The two rooms are referenced in about 66 places, including the
duration model's input features, the digital twin, the benefit study and the offline demo. A room can be taken
out of service with *Report downtime* (maintenance, with a re-plan for approval).

## 6. Tune predictions with your own room times

**Fit to your hospital → Tune predictions with your own room times**, or `/api/v1/ai/calibration-import`.
A department exports past CT room times from its RIS/HIS as CSV and uploads them:

| Column | Required | Accepted values |
|---|---|---|
| `date` | yes | `2026-11-02`, `02/11/2026`, Buddhist-era years (`02/11/2569`) |
| `protocol` | yes | brain / head, chest / thorax, abdomen / abd-pelvis / KUB, CTA / angiography (common spellings) |
| `contrast` | yes | yes / no, with / without, +C / NC |
| `room_minutes` | yes | room-in to room-out, 2–180 min (outside: skipped as a data error) |
| `time`, `machine`, `category`, `mobility`, `weight_kg` | no | used for ordering within a day and as model inputs |

- **No identifiers.** A file with a column that looks like an identifier (HN, MRN, AN, names, national/citizen
  ID, passport, phone, address, e-mail, birth date, accession number, study UID) is refused before any row is
  read, and the refusal names the columns, never their values. Only aggregates are kept: per-protocol factors,
  counts and error metrics. The rows are not stored.
- **Checked on later data.** Rows are sorted by date: the earlier 70% fits a per-protocol median factor (shrunk
  towards 1 and clamped to 0.8–1.25, the live recalibration rule) and conformal P80/P90 spread factors; the later
  30% compares today's model with the tuned one: typical error, bias, and how often the P80/P90 ranges held.
  The verdict counts the P90 range as holding its target when it is within two standard errors of 90% (about
  ±5 points on 120 rows) or no further from 90% than today.
- **Nothing changes until it is applied.** Checking needs `analytics:run` (radiographer, radiologist, analyst);
  applying and removing need `ai:train` (analyst, admin) and are audited. An applied import is stored as a model
  version (`duration_import`) and becomes the **starting point of live recalibration**: as the department's own
  sessions complete, each protocol's factor moves from the imported one towards the live median
  (weight n / (n + 10)); a protocol with fewer than 5 live sessions keeps the imported factor, and the imported
  P80/P90 spread holds until 30 sessions have completed.
- **What it tunes.** The transparent baseline model (the default). A trained quantile model, if one is active,
  is not changed.
- **Template and example.** `GET /ai/calibration-import/template` gives the layout;
  `GET /ai/calibration-import/sample` a synthetic export of a made-up department whose abdomen rooms run 15%
  longer and brain rooms 10% shorter than the model's prior. A check of the 400-row example recovers them
  (abdomen ×1.16, brain ×0.89, chest and CTA ×1.04); in one check on the demo server it lowered the typical error
  on the later 120 rows from 1.48 to 1.33 min, with P90 coverage 94% against 93% for the model as calibrated that
  day.

In the demo the simulated patients follow the model's own synthetic "truth", not an imported department, so an
applied import moves the live predictions away from what the simulation produces, and live recalibration pulls
them back as sessions complete. With a real department's own data the import should be the better starting
point; that has not been tested on real data.

## 7. Room free (scanner-driven rooms)

When a scanner starts a procedure and never reports its end, staff release the room with **Room free**. See
[DICOM.md](DICOM.md#what-it-does).

## 8. What a pre-alert changes in the simulation

`backend/scripts/prealert_effect.py` runs the same synthetic day three times per seed: a suspected stroke
announced by the ambulance crew 15 minutes ahead with nothing of readiness known (the IV line and screen are
done in the ED); the same pre-alert with the line and screen reported done on the way; and the same patient
arriving unannounced at the minute the pre-alerted one actually arrived. Approvals are immediate in all three;
the patient's own durations are the same draw (checked by its examination id; 2 of 20 days could not be paired
and are left out).

| 18 paired days, alerts spread 09:00–17:00 | Arrives unannounced | Pre-alert | Pre-alert + IV line and screen done on the way |
|---|---|---|---|
| Door-to-CT, median | 17.5 min | 17.0 min | 8.2 min |
| Better than unannounced on | — | 11 of 18 days | 18 of 18 days |
| Door-to-CT ≤ 25 min | 18 of 18 | 18 of 18 | 18 of 18 |
| Held room empty before the patient, median | 5.2 min | 6.4 min | — |

How to read it:

- **The pre-alert alone gains little here (median 0.4 min).** In this synthetic department CT staff are on
  site and the routing is approved at once, so there is little to overlap; the patient still needs the IV line
  and screen after arrival. On one day the pre-alert was 6 minutes *worse*: a routine patient started in the
  held room because their predicted room time ended before the emergency would be ready, then ran 33 minutes.
  The hold uses the median prediction (as the digital twin does); protecting the room at P90 would trade routine
  waiting for emergency time and has not been tested.
- **Most of the gain comes from doing the readiness work before arrival (median 8.4 min).** That is a process
  change, an ambulance crew placing the line and reporting the screen, which a department could also get with a
  phone call and a paper checklist. The software's part is carrying that information to the CT team and holding
  the room for the right time. As with the benefit study, the no-software process gets the credit.
- **The cost** is about a minute more of empty room before the emergency.
- With CT staff on call (**Rooms → CT staff on site** off), the pre-alert also hides the call-in time; that was
  not part of this run.

These are simulation results on synthetic data with a model of ETA error, from the live engine with a
wall-clock optimiser budget (runs under different CPU load can differ slightly). They are not evidence about a
real department.

```bash
cd backend
python scripts/prealert_effect.py --seeds 20 --eta 15     # 3 simulated days per seed, each in its own database
```
