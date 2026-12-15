# Measured benefit, with its uncertainty

**Status:** simulation results on synthetic data. They describe the model, not a hospital. Nothing here has
been measured in a real CT department.

Question: how much better is Smart CT Flow than a traditional CT department, how sure are we, and where does it
not help? Every number below comes from `backend/app/simulation/benefit_study.json`. It is regenerated with
`python scripts/benefit_study.py`, and a test re-simulates stored days to check the file still matches the code.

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
| Emergency before CT | 12 min triage + 4 min transport, then the first free room | 6 min triage + 4 min transport |
| Transfers | departure coordinated by phone (+10 min) | same |
| Room breaks down | patients wait for their room | staff re-arrange both lists by hand after 15 min |

The strong department already has every process change a department can make *without* software, so the
difference from it is what the software adds. It is the conservative comparison and the one to quote.

**Smart policy** (as in the Digital Twin): day plan packed from predicted durations across both rooms, arrival
times from the plan, prep bay, the next *ready* patient called, an idle room helping the other, emergencies
routed to the room with the earliest predicted door-to-CT after a 1-minute modelled human approval, rooms held
for an approved emergency, transfers planned from their ETA, and a downtime re-plan approved 2 minutes after a
breakdown. The schedule is built from predictions only; the simulation then plays out the hidden "true"
durations.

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

## Results against the strong department (conservative)

Mean difference per day (95% CI); share of days smart was better. Minutes.

| Scenario | Emergency door-to-CT | Average wait | Long waits (P90) | Overtime after 20:00 | Transfer arrival-to-CT |
|---|---|---|---|---|---|
| Normal day | −10.3 (−10.6 to −9.9); 100% | −3.2 (−3.7 to −2.8); 89% | −8.7 (−9.9 to −7.4); 93% | −36.3 (−44.2 to −29.2); 53% | −12.5 (−13.3 to −11.7); 99% |
| High volume | −10.7 (−11.0 to −10.4); 100% | **+15.7 (+14.6 to +16.9); 2%** | **+31.1 (+28.2 to +34.2); 4%** | −305.5 (−326.2 to −285.4); 100% | −11.3 (−12.2 to −10.3); 96% |
| CT down | −10.5 (−10.8 to −10.1); 99% | −2.6 (−3.6 to −1.6); 69% | −2.4 (−4.9 to +0.1); 59% | −43.4 (−52.0 to −35.4); 55% | −22.4 (−24.2 to −20.7); 98% |
| Many emergencies | −10.5 (−10.7 to −10.2); 100% | −3.5 (−4.1 to −2.9); 86% | −9.1 (−11.0 to −7.2); 82% | −36.3 (−44.2 to −29.2); 54% | −16.3 (−17.5 to −15.2); 98% |

Levels on a normal day (strong → smart): door-to-CT 20.7 → 10.5 min, average wait 11.4 → 8.1 min, overtime
36.3 → 0.0 min, transfer arrival-to-CT 35.3 → 22.8 min. The overtime share is low because on about half the
days neither department ran over; smart had no overtime on any normal day.

## Results against the typical department

| Scenario | Emergency door-to-CT | Average wait | Long waits (P90) | Overtime after 20:00 | Transfer arrival-to-CT |
|---|---|---|---|---|---|
| Normal day | −16.5 (−16.9 to −16.2); 100% | −47.3 (−49.4 to −45.4); 100% | −151.1 (−157.3 to −145.1); 100% | −140.2 (−149.7 to −130.8); 100% | −60.5 (−65.8 to −55.3); 100% |
| High volume | −16.6 (−16.9 to −16.3); 100% | −40.0 (−42.1 to −37.7); 100% | −151.8 (−158.2 to −145.3); 100% | −438.4 (−443.6 to −433.0); 100% | −59.2 (−63.6 to −54.7); 100% |
| CT down | −16.7 (−17.0 to −16.3); 100% | −49.8 (−52.0 to −47.7); 100% | −154.2 (−161.2 to −147.4); 100% | −173.7 (−184.1 to −163.2); 100% | −73.7 (−79.9 to −67.7); 100% |
| Many emergencies | −17.0 (−17.2 to −16.7); 100% | −50.2 (−52.1 to −48.3); 100% | −158.6 (−164.6 to −152.5); 100% | −161.0 (−170.5 to −151.1); 100% | −66.9 (−72.5 to −61.4); 100% |

Most of this larger gap comes from the process changes the strong department also has (prep bay, faster triage,
an idle room helping), not from the software.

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
| 10% shorter than predicted | −10.3 (−10.6 to −10.1); 100% | −2.9 (−3.1 to −2.6); 99% | −7.9 (−8.6 to −7.2); 98% | −35.1 (−42.9 to −28.2); 51% | −11.8 (−12.4 to −11.2); 100% |
| 20% longer than predicted | −10.3 (−10.8 to −9.9); 100% | **+8.5 (+7.2 to +9.8); 20%** | **+17.3 (+13.3 to +21.3); 27%** | −35.5 (−43.6 to −27.9); 74% | −28.6 (−31.1 to −26.2); 97% |

## What this supports, and what it does not

Supported, within the model:

- **Emergencies reach CT about 10 minutes sooner** than in a well-run department without the software, on 99–100%
  of simulated days in every scenario, including CT down and twice the emergencies. This rests on routing to
  the room with the earliest predicted door-to-CT, a 1-minute approval and holding the room. It does not depend
  on the duration predictions being exact (it held at ±20% duration error).
- **The day ends on time.** No overtime on any normal day, at most 7 minutes on a many-emergency day, and 73
  instead of 378 minutes on average on high-volume days. On no simulated day, in any scenario, did smart run more
  overtime than the strong department.
- **Transfers wait 11–22 minutes less** after arrival, from ETA-based planning and pre-registration.

Not supported, or only with conditions:

- **Shorter routine waits are modest and conditional.** About 3 minutes on normal days (−28%), but **15.7
  minutes longer** on high-volume days. There smart keeps the day short, where the 15-min slot department
  runs 6 hours over. That is a trade-off for the department to choose, not a free gain. The gain also turns
  into a loss if real durations run 20% longer than predicted.
- The intervals cover variation between simulated days only. They say nothing about how well the simulation
  matches a real department: the baselines, arrival behaviour and durations are all modelled.
- Synthetic patients only. Emergency timing and mix follow US emergency-department statistics (NHAMCS) and
  transfer routes follow OpenStreetMap; neither is the deploying hospital's data.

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
  headline tiles with 95% intervals, a strip of single days per metric, prediction coverage against its
  targets, the sensitivity table, and *Re-run on 50 new days* for roles with `analytics:run`.
- Tests: `app/tests/test_benefit.py` (baselines, downtime, duration bias, coverage, statistics, stored-study
  reproducibility, API) and `src/components/backend/BenefitStudyPanel.test.tsx`.
