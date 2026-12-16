# Measured benefit, with its uncertainty

**Status:** simulation results on synthetic data. They describe the model, not a hospital. Nothing here has
been measured in a real CT department.

Question: how much better is Smart CT Flow than a traditional CT department, how sure are we, and where does it
not help? Every number below comes from `backend/app/simulation/benefit_study.json`. It is regenerated with
`python scripts/benefit_study.py`, and a test re-simulates stored days to check the file still matches the code.

> **Correction (16 Dec 2026).** The first version of this study (commit ee8b6ed) reported that emergencies reach CT
> about 10 minutes sooner than in a strong traditional department. That strong department still took 6 min to
> triage and 4 min to transport an emergency, with an unbriefed team, and registered transfers only on arrival.
> A department can change all of that without software: a direct-to-CT protocol with a phone pre-alert, and
> registration from the referral call. Credited with those changes, the strong department leaves the software
> **about 1.3 minutes** of emergency door-to-CT, not 10, and about 2 minutes of transfer arrival-to-CT on a normal
> day, not 12. The results below are the corrected ones. Smart's own results and the typical department did not
> change.

## How it is measured

**Same patients, three ways.** Each synthetic day (patients, emergencies, transfers and their true durations) is
simulated three times: with the smart policy and with two traditional departments. Differences between
policies are therefore not luck of the draw (common random numbers).

**Two baselines**, because "traditional" is an assumption we chose:

| | Typical traditional department | Strong traditional department (no software) |
|---|---|---|
| Booking | 15-min slots, fixed lanes (contrast and ICU on CT-2) | same |
| IV cannulation | in the scanner room | in a prep bay |
| Idle room | waits for its own list | takes ready patients waiting for the other room |
| Emergency before CT | 12 min triage + 4 min transport, unbriefed team (+1.5 min in the room), then the first free room | direct to CT after a phone pre-alert: 1 min to decide and call (the minute smart spends on approval), the room's own transport (1–2 min), briefed team, then the first free room |
| Transfers | departure coordinated by phone (+10 min), registered on arrival (12 min) | departure the same; registered from the referral call (1 min on arrival) |
| Room breaks down | patients wait for their room | staff re-arrange both lists by hand after 15 min |

The strong department has every process change we could identify that a department can make *without* software,
so the difference from it is what the software adds. It is the conservative comparison and the one to quote. The
difference between the typical and the strong department is what those process changes alone give.

**Smart policy** (as in the Digital Twin): day plan packed from predicted durations across both rooms, arrival
times from the plan, prep bay, the next *ready* patient called, an idle room helping the other, emergencies
routed to the room with the earliest predicted door-to-CT after a 1-minute modelled human approval, rooms held
for an approved emergency, transfers planned from their ETA and pre-registered, and a downtime re-plan approved 2
minutes after a breakdown. The schedule is built from predictions only; the simulation then plays out the hidden
"true" durations.

**Scenarios** (200 days each, seeds 1–200; 1,200 simulated days with the sensitivity runs):

| Scenario | Day |
|---|---|
| Normal day | 95 scheduled patients, 4 emergencies, about 5% transfers |
| High volume | 120 scheduled patients |
| CT down | the normal day, with one room (random) out of service for 30–120 min starting between 09:00 and 15:00 |
| Many emergencies | 8 emergencies, twice the usual number |

**Uncertainty reported** for each metric (smart minus traditional, so negative is better):

- the mean over days with a **95% confidence interval** (paired bootstrap, 4,000 resamples, fixed seed). It says
  how precisely the simulation pins the average, given the model;
- the **share of days** on which smart was better;
- the **spread of single days** (10th to 90th percentile of the daily difference): what one day may look like;
- **prediction coverage**: how often the true room time was within the predicted P80 / P90 duration, and a
  transfer was CT-ready by its predicted P80 / P90 time;
- **sensitivity**: true durations 10% shorter or 20% longer than the prediction model expects, with the
  predictions unchanged.

## Results against the strong department (what the software adds)

Mean difference per day (95% CI); share of days smart was better. Minutes.

| Scenario | Emergency door-to-CT | Average wait | Long waits (P90) | Overtime after 20:00 | Transfer arrival-to-CT |
|---|---|---|---|---|---|
| Normal day | −1.3 (−1.6 to −1.0); 71% | −3.1 (−3.6 to −2.7); 89% | −8.4 (−9.6 to −7.2); 88% | −36.3 (−44.2 to −29.2); 53% | −2.1 (−2.9 to −1.3); 61% |
| High volume | −1.3 (−1.6 to −1.0); 71% | **+16.0 (+14.9 to +17.1); 2%** | **+31.8 (+29.0 to +34.9); 2%** | −305.5 (−326.2 to −285.5); 100% | +0.4 (−0.5 to +1.4); 46% |
| CT down | −1.3 (−1.6 to −0.9); 75% | −2.1 (−3.1 to −1.1); 67% | −0.9 (−3.5 to +1.8); 56% | −43.7 (−52.5 to −35.6); 54% | −10.7 (−12.5 to −8.9); 83% |
| Many emergencies | −1.4 (−1.7 to −1.2); 78% | −2.6 (−3.3 to −2.0); 79% | −6.4 (−8.3 to −4.5); 77% | −36.3 (−44.1 to −29.2); 53% | −4.8 (−5.8 to −3.8); 77% |

Levels on a normal day (strong → smart): door-to-CT 11.7 → 10.5 min, average wait 11.3 → 8.1 min, overtime
36.3 → 0.0 min, transfer arrival-to-CT 24.9 → 22.8 min. Emergency door-to-CT was worse with smart on 45–57 of the
200 days, depending on the scenario. The overtime share is low because on about half the days neither department
ran over; smart had no overtime on any normal day.

## Where the gain over a typical department comes from

Typical → strong is what the process changes alone give; strong → smart is what the software adds on top. Means
per day, minutes; the software's part with its 95% CI.

| Normal day | Typical | Process changes, no software | The software on top | Smart |
|---|---|---|---|---|
| Emergency door-to-CT | 27.0 | −15.3 | −1.3 (−1.6 to −1.0) | 10.5 |
| Average wait | 55.5 | −44.2 | −3.1 (−3.6 to −2.7) | 8.1 |
| Long waits (P90) | 170.5 | −142.7 | −8.4 (−9.6 to −7.2) | 19.4 |
| Overtime after 20:00 | 140.2 | −103.8 | −36.3 (−44.2 to −29.2) | 0.0 |
| Transfer arrival-to-CT | 83.3 | −58.5 | −2.1 (−2.9 to −1.3) | 22.8 |

| Software's part elsewhere | Door-to-CT | Average wait | Overtime | Transfer arrival-to-CT |
|---|---|---|---|---|
| High volume | −1.3 of −16.6 | **+16.0** of −40.0 | −305.5 of −438.4 | +0.4 of −59.2 |
| CT down | −1.3 of −16.7 | −2.1 of −49.8 | −43.7 of −173.7 | −10.7 of −73.7 |
| Many emergencies | −1.4 of −17.0 | −2.6 of −50.2 | −36.3 of −161.0 | −4.8 of −66.9 |

Against a typical department, smart is better on every metric on 100% of days, by 16.5 min door-to-CT and 47 min
average wait on a normal day. More than 90% of that comes from process changes. The software's own part is
concentrated in overtime (the day planned from predicted room times) and in transfers when a room breaks down.

## Prediction coverage

| | Duration P80 | Duration P90 | Transfer CT-ready P80 | Transfer CT-ready P90 |
|---|---|---|---|---|
| Target | 80% | 90% | 80% | 90% |
| Held (normal day; other scenarios within 2 points) | **69%** | **84%** | **71%** | 92% |

The ranges are too narrow. The simulation plans with the duration model *uncalibrated* (no per-protocol factors
and no spread fitted from completed scans); the live system recalibrates from completed sessions and reaches
76–80% / 90–95% on synthetic days (README). Either way, real ranges must be calibrated on the hospital's own data.

## Sensitivity: when real durations differ from the predictions

Normal day, against the strong department:

| True room times | Emergency door-to-CT | Average wait | Long waits (P90) | Overtime | Transfer arrival-to-CT |
|---|---|---|---|---|---|
| 10% shorter than predicted | −1.3 (−1.5 to −1.1); 79% | −2.8 (−3.0 to −2.5); 100% | −7.7 (−8.4 to −7.0); 97% | −35.1 (−42.8 to −28.2); 51% | −0.8 (−1.4 to −0.3); 56% |
| 20% longer than predicted | −1.6 (−2.0 to −1.3); 75% | **+8.9 (+7.6 to +10.2); 16%** | **+19.8 (+15.8 to +23.9); 25%** | −33.1 (−41.3 to −25.3); 65% | −16.4 (−18.8 to −14.2); 87% |

## What this supports, and what it does not

Supported, within the model:

- **The day ends on time.** This is the software's largest own effect: no overtime on any normal day, at most 7
  minutes on a many-emergency day, and 73 instead of 378 minutes on average on high-volume days. Smart ran more
  overtime than the strong department on 1 of the 800 days (a CT-down day). It comes from planning the day from
  predicted room times instead of 15-min slots.
- **When a room breaks down, transfers wait about 11 minutes less** after arrival (−10.7, 95% CI −12.5 to −8.9).
  The likely cause is the re-plan proposed 2 minutes after the breakdown instead of a hand re-plan after 15,
  together with transfer slots planned from the ETA; the study does not separate the two.
- **Emergencies reach CT about 1.3 minutes sooner** than in a department with the same direct-to-CT protocol,
  from routing to the room with the earliest predicted door-to-CT and holding it. Small, consistent in every
  scenario (95% CI about −1.6 to −1.0), and better on 71–78% of days, worse on the rest.

Not supported, or only with conditions:

- **Most of the gain over a typical department is not the software's.** Sending pre-alerted emergencies
  straight to CT, a prep bay, pre-registering transfers and letting an idle room help give 15 of the 16.5 minutes
  of door-to-CT and 44 of the 47 minutes of waiting. The software may make those changes easier to adopt and keep
  (pre-alerts, shared transfer status), but this study does not show that.
- **Shorter routine waits are modest and conditional.** About 3 minutes on normal days, but **16 minutes longer**
  on high-volume days. There smart keeps the day short, where the 15-min slot department runs 6 hours over. That
  is a trade-off for the department to choose, not a free gain. The gain also turns into a loss if real
  durations run 20% longer than predicted.
- **Transfers outside a breakdown:** about 2 minutes on a normal day, nothing on high-volume days.
- The intervals cover variation between simulated days only. They say nothing about how well the simulation
  matches a real department: the baselines, arrival behaviour and durations are all modelled.
- Synthetic patients only. Emergency timing and mix follow US emergency-department statistics (NHAMCS) and
  transfer routes follow OpenStreetMap; neither is the deploying hospital's data.

For context, published interventions that remove hand-offs around the scan are of the order of the process-change
effect here, not the software's. For example, in a cluster-randomised trial at four US stroke centres, automated
large-vessel-occlusion detection with group messaging to the team cut door-to-groin time by 11.2 minutes (95% CI
−18.2 to −4.2; Martinez-Gutierrez et al., JAMA Neurology 2023,
[doi:10.1001/jamaneurol.2023.3206](https://doi.org/10.1001/jamaneurol.2023.3206)).

Still needed before any real claim: the hospital's own timestamps (orders, arrival, room in/out, scan
start/end, emergency door times) for 3–6 months, to calibrate durations and ranges, model the department's
actual booking rules as the baseline, and re-run this study against it. Then a Shadow Mode period alongside real
operations.

## What the evaluation changed in the system

Measuring over many days exposed three problems, now fixed:

1. **Rooms held idle for a transfer.** The day planner fixed a room's timeline at a transfer's CT-ready time,
   so everyone listed after it waited: holes of 3½–9 hours. On a 30-day check, smart overtime was *worse* than
   traditional on average (+118 min). The live demo day had a 3-hour gap on CT-2 from 08:13. The planner now
   holds back a patient who is not ready and keeps filling the room
   (`app/scheduler/heuristic.py`, `test_a_patient_released_late_does_not_hold_up_the_patients_listed_after_it`).
2. **The day plan booked rooms at about 100% of expected room time** (P50 × 1.08), so delays piled up all
   afternoon. Against the strong department, routine waits were twice as long (22.8 vs 11.1 min on 30 days).
   The plan now turns spare hours into slack. It uses the most generous of P50 × 1.25 / 1.2 / 1.15 / 1.1 / 1.08
   whose plan still ends by 19:30 (`pack_day`, used by the simulation and the live booking plan). The rule and
   its numbers were chosen on seeds 1001–1030 (normal, high-volume and many-emergency days), not on the study's
   seeds 1–200.
3. **A proposal could show the next patient starting inside an active exam.** The active exam's row ended at
   room-in + P50, while the planner placed the next patient after the exam's phase-based remaining time. This
   showed when an exam ran faster than predicted, or when a scanner had reported its MPPS in progress. The row
   now ends when the planner expects the room to be free (`app/services/schedule.py`). Operationally nothing
   was interrupted: rooms only free when the exam ends.

A fourth problem was in the study itself: the overstated strong baseline described in the correction above
(`test_strong_emergency_reaches_ct_as_fast_as_smart_when_nothing_is_in_the_way` now pins the fix).

## Reproduce

```bash
cd backend
python scripts/benefit_study.py                                   # 200 days per scenario (~15 s, 4 processes)
python scripts/benefit_study.py --days 50 --first-seed 1001 --no-write   # other seeds, print only
```

- API: `GET /api/v1/analytics/benefit` (stored study, any signed-in role) and `POST /api/v1/analytics/benefit/run`
  (`{"days": 2–200, "first_seed": …}`, `analytics:run`; 50 days take about 4 s, 200 days about 15 s).
  Re-running seeds 1–200 through the API returns exactly the stored numbers.
- UI: Digital Twin → *Measured benefit across 200 simulated days per scenario*: scenario and baseline switches,
  headline tiles with 95% intervals, a strip of single days per metric, where the gain over a typical department
  comes from (process changes vs the software), prediction coverage against its targets, the sensitivity table,
  and *Re-run on 50 new days* for roles with `analytics:run`.
- Tests: `app/tests/test_benefit.py` (baselines, downtime, duration bias, coverage, statistics, stored-study
  reproducibility, API) and `src/components/backend/BenefitStudyPanel.test.tsx`.
