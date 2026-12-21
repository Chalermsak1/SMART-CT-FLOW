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

Which pathways wait for kidney function is the **department's rule**, set by a radiologist on the department
rules page ([§9](#9-department-rules-the-readiness-card-and-the-referral-message)). Until the department saves
its own, the defaults are examples and the page says so: pulmonary embolism, acute abdomen and referrals wait
for eGFR; stroke and major trauma do not (they are scanned without waiting, as many stroke pathways do).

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

### Adding a CT room

**Fit to your hospital → Rooms → Add a CT room**, or `POST /api/v1/machines` with an id (`CT-3`), a name, a lane
and the scanner's DICOM AE title (`department:settings`: radiologist, admin; audited and logged).

- **It works like its lane's reference room**: a fast-track room copies CT-1, a complex room CT-2 (capabilities
  per protocol, speed, ED transport, staff, injector, weight limit, ICU). Its local facts are then edited like
  any room's.
- **It joins the plan by approval.** It is available at once, but the approved plan does not use it until a
  re-optimisation that includes it is approved; until then only idle-room assist sends ready patients there.
  The planner treats every room of a lane alike: a complex patient in CT-3 is not "off lane". A new day is booked
  across all rooms.
- **Everything live uses it**: the simulation scans in it, emergency routing offers it, the KPIs and the room
  cards show it, the scanner gateway accepts its AE title (in production also list it in
  `SMARTCT_DICOM_ALLOWED_AETS`), and Shadow Mode replays the live state on all rooms.
- **Predictions.** The baseline model predicts it from its own speed and set-up times. A trained model has never
  seen it, so it predicts it as its lane's reference room until a model is trained on data that includes it.
- **Removing.** A room that was never used can be removed. CT-1 and CT-2, and any room that history refers to
  (sessions, queue entries, plans, scanner steps, examinations, emergency routings), are kept: take them out of
  service with *Report downtime* instead. Event-log lines about a removed room stay, detached from it.
- **What stays at two rooms**: the benefit study, the Digital Twin, Shadow Mode's whole-day replay and the
  offline demo model the reference department (CT-1 and CT-2). Their numbers are not about a three-room
  department.

Tested end to end (`backend/app/tests/test_third_room.py`): with CT-3 added and a plan approved, complex patients
are planned into it, scanned in it within 90 simulated minutes, counted in its utilisation, offered to an
emergency, and replayed by Shadow Mode with every patient served.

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
- **What it tunes.** Always the transparent baseline model (the default), which live recalibration then
  refines. If a trained quantile model is in use, the check is made against that model: the same per-protocol
  factor and conformal P80/P90 spread are fitted on top of the model's own calibration and compared on the
  later 30%. Applying adjusts that model version too, and the adjustment comes back whenever it is activated
  (also after a restart). Predictions from it show the factor (`adjustments.local_import_factor`). A trained
  model has no live recalibration, so its adjustment stays as imported until it is removed. A model trained
  *after* the import is not adjusted, because the rows are not kept to re-fit it: the card says so, and
  checking the file again tunes it. With the synthetic example and a model trained on 1,200 synthetic samples,
  the check lowered the typical error from 1.68 to 1.44 min, the bias from −0.62 to −0.04 min, and brought P90
  coverage from 94% to 90%. The factors are relative to the trained model's own predictions (abdomen ×1.03,
  brain ×0.83), not to the baseline's.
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
  The hold uses the median prediction (as the digital twin does). Judging it at P90 instead was tested (below)
  and did not help.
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

**Holding the room at P90 instead of P50.** A routine patient may start in a held room only if its predicted
room time ends before the emergency is expected to be ready. Judging that by the routine patient's P90 rather
than its median was compared on 30 paired days per ETA (the pre-alert arm, identical plans with the
deterministic optimiser, 16 Dec 2026):

| Pre-alert ETA | Days the rule changed anything | Door-to-CT, mean change | Better / worse days | Room empty before the emergency, mean |
|---|---|---|---|---|
| 15 min | 5 of 30 | +0.01 min | 1 / 2 | 8.3 → 10.7 min |
| 30 min | 8 of 30 | −0.06 min | 4 / 2 | 7.9 → 12.0 min |

The longest door-to-CT did not change (24.5 and 21.6 min) and no emergency passed 25 minutes under either rule.
The P90 rule kept the room empty 2–4 minutes longer per pre-alert on average (up to 21 minutes on single days),
time taken from routine patients, for no measurable emergency gain, so the median rule stays. The 6-minute
overrun above came from a run with the wall-clock optimiser, whose plans differ; it did not recur in these runs.
Reproduce with `--hold p50` and `--hold p90` (commands below).

```bash
cd backend
python scripts/prealert_effect.py --seeds 20 --eta 15     # 3 simulated days per seed, each in its own database
SMARTCT_OPTIMIZER_DETERMINISTIC=true python scripts/prealert_effect.py --seeds 30 --eta 15 --hold p50
SMARTCT_OPTIMIZER_DETERMINISTIC=true python scripts/prealert_effect.py --seeds 30 --eta 15 --hold p90
```

## 9. Department rules, the readiness card and the referral message

**Department rules** (Live view → *Department rules*, radiologist or admin; `GET / PUT /api/v1/department/settings`).
For each pathway (stroke, trauma, pulmonary embolism, acute abdomen, urgent and semi-urgent referrals):

| Rule | Choices | Default |
|---|---|---|
| Contrast scan waits for kidney result | waits / does not wait | stroke and trauma do not wait; the rest wait |
| Items count once | reported / checked against the original | reported |

Also on the page: the IV the department asks referring hospitals for (added to the referral message) and the
idle time after which shared computers sign themselves out (5–120 minutes, default 15). A change applies to
patients registered after it is saved, is versioned and audited with the values before and after. The page says
*Example defaults — your department must confirm these* until it is first saved.

**The readiness card** (*Open case* on any referral or emergency; `GET /api/v1/cases/{transfer|emergency}/{id}`).
Six items: previous contrast reaction, kidney disease / dialysis / acute kidney injury, eGFR (with its date), IV
line, weight, imaging done elsewhere. Each is *Not known*, *Reported · not checked* (with the channel, who entered
it, when it happened and when it was entered), *Checked against original*, or *Differs from original* (both
values kept; the original's is used; radiologists alerted).

| Who | Can |
|---|---|
| Coordinator, ER staff, nurse, radiographer, radiologist | record what was reported, with its source (`readiness:record`) |
| Nurse, radiographer, radiologist | check a reported item against the original after arrival (`readiness:check`) |
| Radiologist | acknowledge a "yes" or a difference; decide whether imaging done elsewhere is used or repeated (`clinical:decide`) |
| Referring hospital accounts | nothing: the case is the CT department's working record; they see their referral's status |

A "yes" to a contrast reaction or kidney disease keeps the contrast screen open until a radiologist
acknowledges it. The card completes the matching ED or preparation task (screen, eGFR, IV) once its items reach
the rule's level, and never changes a task a person completed or waived. The card never judges a value. Below the
card, *What happened* lists each step with when it happened and when it was entered, on the department's clock;
*Full change history* lists the audit rows with the server's own time.

**The referral message and the reply** (referral actions *Send what we need* and *Paste reply*, receiving
hospital staff). The message is Thai text built from the department's rules, naming the patient only by the
referral code, ending with an eight-line reply form. A person copies it into the channel the hospitals already
use (a LINE group, phone, fax) and marks it sent; nothing is sent by the system. The pasted reply is read by
fixed rules; the code on its first line must match the case or nothing is saved; each item that was read is
shown with a tick box, and only ticked items are saved, as *reported by LINE*. API:
`GET /api/v1/transfers/{id}/message`, `POST …/message/sent`, `POST …/reply/preview` (saves nothing),
`POST …/reply`.

**Referral measures** (Live view → *Referral measures*, `analytics:run`; `GET /api/v1/analytics/referral-measures`):
acceptance to arrival, notice before arrival, door/arrival to CT, items not known when the patient arrived,
reported items that differed from the original, imaging done elsewhere used or repeated, and proposals not
followed. Counts and minutes only; values are held back below five cases.

**Approval measures** (Live view → *Approval measures*, `analytics:run`; `GET /api/v1/analytics/approval-measures`):
what happened to each proposal today (approved, rejected, rolled back, replaced before a decision, still waiting),
by kind and by the role that decided; how long emergency routings waited for a decision, how many went past the
department's time and how many alerts were repeated; rooms staff forced away from the software's pick; and
approvals made within 10 seconds of the proposal, a prompt to look at how proposals are checked rather than proof
that one was not. Counts and minutes only.

**Approval escalation** (*Department rules*, `department:settings`): an emergency routing that waits longer than
the department's time (default 3 minutes, 1–30) repeats its critical alert at each multiple of that time and asks
any radiologist or chief radiographer on duty to decide; the emergency board shows the wait. Escalating never
approves, rejects or changes anything.

