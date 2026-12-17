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

> **Change (17 Dec 2026): busy days and calibrated predictions.** The previous version showed routine waits **16
> minutes longer** than in the strong department on high-volume days. Two causes, both fixed and tested on seeds
> outside the study's: the day plan crammed a day that could not fit by 19:30 into P50 × 1.08 (about 100% of
> expected room time, and it still ran late), and the simulation predicted with the *uncalibrated* model, whose P50s
> were 4–10% short per protocol. The plan now never books tighter than P50 × 1.15, and the simulation predicts with
> a calibration fitted on separate days, as the live system recalibrates from completed scans. High-volume routine
> waits are now 3.0 minutes *shorter* than in the strong department, at a price: smart's high-volume overtime rose
> from 73 to 198 minutes (the strong department's is 380). Details under *What the evaluation changed*. The study
> also counts a new outcome: routine patients pushed back by the day's emergencies.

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
"true" durations. Predictions come from the transparent baseline model with per-protocol factors and P80/P90
spread fitted on 30 earlier synthetic days (seeds 1001–1030, `app/simulation/duration_calibration.json`), with the
same rules the live system uses when it recalibrates from completed scans. A real department would fit them on its
own history first.

**Scenarios** (200 days each, seeds 1–200; 1,200 simulated days with the sensitivity runs):

| Scenario | Day |
|---|---|
| Normal day | 95 scheduled patients, 4 emergencies, about 5% transfers |
| High volume | 120 scheduled patients |
| CT down | the normal day, with one room (random) out of service for 30–120 min starting between 09:00 and 15:00 |
| Many emergencies | 8 emergencies, twice the usual number |

**Who pays for the emergencies.** Each day is also replayed under each policy *without* its emergencies (same
patients, same plan). A routine patient counts as *delayed by emergencies* if they enter the room more than 5
minutes later than in that replay. This shows whether faster emergency routing is bought by pushing more routine
patients back.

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

| Scenario | Emergency door-to-CT | Average wait | Long waits (P90) | Overtime after 20:00 | Transfer arrival-to-CT | Routine patients delayed by emergencies |
|---|---|---|---|---|---|---|
| Normal day | −1.4 (−1.7 to −1.0); 74% | −3.9 (−4.3 to −3.5); 96% | −10.4 (−11.4 to −9.4); 96% | −37.0 (−45.2 to −29.7); 53% | −2.3 (−3.2 to −1.5); 62% | −1.4 (−2.8 to −0.1); 52% |
| High volume | −1.5 (−1.8 to −1.2); 77% | −3.0 (−3.4 to −2.5); 85% | −8.3 (−9.4 to −7.2); 88% | −181.6 (−203.7 to −160.1); 96% | −2.5 (−3.4 to −1.7); 67% | −0.1 (−1.9 to +1.6); 46% |
| CT down | −1.3 (−1.7 to −0.9); 72% | −4.9 (−5.8 to −4.1); 81% | −6.3 (−8.5 to −3.9); 69% | −42.8 (−51.4 to −34.8); 54% | −11.2 (−13.0 to −9.5); 85% | −1.3 (−3.1 to +0.6); 53% |
| Many emergencies | −1.5 (−1.7 to −1.2); 79% | −5.1 (−5.7 to −4.6); 92% | −11.8 (−13.3 to −10.4); 87% | −35.3 (−43.6 to −27.8); 52% | −5.7 (−6.8 to −4.5); 76% | −3.5 (−4.8 to −2.1); 63% |

The last column is in patients per day, the others in minutes.

Levels on a normal day (strong → smart): door-to-CT 11.6 → 10.3 min, average wait 11.1 → 7.2 min, overtime
37.2 → 0.2 min, transfer arrival-to-CT 24.7 → 22.3 min, routine patients delayed by emergencies 18.5 → 17.1.
Emergency door-to-CT was worse with smart on 42–57 of the 200 days, depending on the scenario. The overtime share is
low because on about half the days neither department ran over.

## Where the gain over a typical department comes from

Typical → strong is what the process changes alone give; strong → smart is what the software adds on top. Means
per day, minutes; the software's part with its 95% CI.

| Normal day | Typical | Process changes, no software | The software on top | Smart |
|---|---|---|---|---|
| Emergency door-to-CT | 27.0 | −15.4 | −1.4 (−1.7 to −1.0) | 10.3 |
| Average wait | 55.5 | −44.4 | −3.9 (−4.3 to −3.5) | 7.2 |
| Long waits (P90) | 170.5 | −142.9 | −10.4 (−11.4 to −9.4) | 17.2 |
| Overtime after 20:00 | 140.2 | −103.0 | −37.0 (−45.2 to −29.7) | 0.2 |
| Transfer arrival-to-CT | 83.3 | −58.7 | −2.3 (−3.2 to −1.5) | 22.3 |
| Routine patients delayed by emergencies | 25.8 | −7.3 | −1.4 (−2.8 to −0.1) | 17.1 |

| Software's part elsewhere | Door-to-CT | Average wait | Overtime | Transfer arrival-to-CT | Delayed by emergencies |
|---|---|---|---|---|---|
| High volume | −1.5 of −16.8 | −3.0 of −59.0 | −181.6 of −312.9 | −2.5 of −62.2 | −0.1 of −9.8 |
| CT down | −1.3 of −16.8 | −4.9 of −52.9 | −42.8 of −173.6 | −11.2 of −74.4 | −1.3 of +0.1 |
| Many emergencies | −1.5 of −17.0 | −5.1 of −52.8 | −35.3 of −159.1 | −5.7 of −67.8 | −3.5 of −13.7 |

Against a typical department, smart is better on the first five metrics on 100% of days, by 16.7 min door-to-CT
and 48 min average wait on a normal day. More than 90% of that comes from process changes. The software's own part
is largest in overtime (the day planned from predicted room times) and in transfers when a room breaks down.

## Prediction coverage

| | Duration P80 | Duration P90 | Transfer CT-ready P80 | Transfer CT-ready P90 |
|---|---|---|---|---|
| Target | 80% | 90% | 80% | 90% |
| Held (normal day; other scenarios within 2 points) | 81% | 91% | **71%** | 93% |

Room-time ranges hold at their targets once the model is calibrated; before the calibration they held only 69% /
84%, as the live system's uncalibrated baseline does on synthetic days until enough scans have completed. On real
patients the factors and spread must come from the hospital's own history. The transfer CT-ready P80 is still too
narrow (71%): the ETA model has no calibration step yet.

## Sensitivity: when real durations differ from the predictions

Normal day, against the strong department:

| True room times | Emergency door-to-CT | Average wait | Long waits (P90) | Overtime | Transfer arrival-to-CT | Delayed by emergencies |
|---|---|---|---|---|---|---|
| 10% shorter than predicted | −1.1 (−1.4 to −0.9); 76% | −3.1 (−3.3 to −2.9); 100% | −8.4 (−9.1 to −7.8); 99% | −35.8 (−43.8 to −28.7); 51% | −1.3 (−1.9 to −0.7); 60% | −1.1 (−1.9 to −0.3); 56% |
| 20% longer than predicted | −1.5 (−1.9 to −1.1); 70% | **+2.9 (+1.7 to +4.0); 40%** | **+3.7 (+0.2 to +7.4); 48%** | −32.8 (−41.2 to −24.9); 66% | −16.3 (−18.6 to −14.1); 91% | **+3.6 (+1.9 to +5.4); 40%** |

## What this supports, and what it does not

Supported, within the model:

- **The day ends on time, or much sooner than without the software.** Its largest own effect: about 0 minutes of
  overtime on normal and CT-down days (3 of 200 days each ran over, at most 54 minutes), 2 minutes on average on
  many-emergency days, and 198 instead of 380 minutes on high-volume days. It comes from planning the day from
  predicted room times instead of 15-min slots. Smart ran more overtime than the strong department on 24 of the 800
  days (14 many-emergency, 9 high-volume, 1 normal day).
- **Routine waits are shorter in every scenario**: 3.9 minutes on average on a normal day (long waits 10.4 minutes
  shorter), 3.0 on high-volume days, 4.9 when a room breaks down and 5.1 on many-emergency days, better on 81–96%
  of days.
- **When a room breaks down, transfers wait about 11 minutes less** after arrival (−11.2, 95% CI −13.0 to −9.5).
  The likely cause is the re-plan proposed 2 minutes after the breakdown instead of a hand re-plan after 15,
  together with transfer slots planned from the ETA; the study does not separate the two.
- **Emergencies reach CT about 1.4 minutes sooner** than in a department with the same direct-to-CT protocol,
  from routing to the room with the earliest predicted door-to-CT and holding it. Small, consistent in every
  scenario (95% CI about −1.8 to −0.9), and better on 72–79% of days, worse on the rest.
- **The emergencies do not push more routine patients back.** About 17 routine patients a day enter the room more
  than 5 minutes late because of the day's emergencies, about the same as in the strong department (1.4 fewer on
  a normal day, 3.5 fewer on many-emergency days, no difference on high-volume and CT-down days). Holding a room
  for an emergency does not show up as extra delay for the list.

Not supported, or only with conditions:

- **Most of the gain over a typical department is not the software's.** Sending pre-alerted emergencies
  straight to CT, a prep bay, pre-registering transfers and letting an idle room help give 15.4 of the 16.7
  minutes of door-to-CT and 44 of the 48 minutes of waiting. The software may make those changes easier to adopt
  and keep (pre-alerts, shared transfer status), but this study does not show that.
- **Busy days are a trade-off the department sets.** A 120-patient day does not fit by 19:30 either way. Smart now
  books it at P50 × 1.15: 198 minutes of overtime summed over both rooms, against 380 in the 15-min slot
  department. Booking it tighter would cut overtime and lengthen waits (see *What the evaluation changed*). The
  1.15 floor is our choice, not a measured optimum.
- **The gains depend on calibrated predictions.** If real durations run 20% longer than the calibrated model
  expects, routine waits are 2.9 minutes *longer* than in the strong department and 3.6 more routine patients a
  day are pushed back by emergencies; overtime and transfers still improve. With the uncalibrated model, routine
  waits on high-volume days were 16 minutes longer. A department must calibrate on its own history before go-live
  and watch prediction accuracy after.
- **Transfers outside a breakdown:** about 2–3 minutes on normal and high-volume days.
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

Measuring over many days exposed four problems, now fixed:

1. **Rooms held idle for a transfer.** The day planner fixed a room's timeline at a transfer's CT-ready time,
   so everyone listed after it waited: holes of 3½–9 hours. On a 30-day check, smart overtime was *worse* than
   traditional on average (+118 min). The live demo day had a 3-hour gap on CT-2 from 08:13. The planner now
   holds back a patient who is not ready and keeps filling the room
   (`app/scheduler/heuristic.py`, `test_a_patient_released_late_does_not_hold_up_the_patients_listed_after_it`).
2. **The day plan booked rooms at about 100% of expected room time** (P50 × 1.08), so delays piled up all
   afternoon. Against the strong department, routine waits were twice as long (22.8 vs 11.1 min on 30 days).
   The plan now turns spare hours into slack. It uses the most generous of P50 × 1.25 / 1.2 / 1.15 whose plan
   still ends by 19:30 (`pack_day`, used by the simulation and the live booking plan). The rule and its numbers
   were chosen on seeds 1001–1030 (normal, high-volume and many-emergency days), not on the study's seeds 1–200.
3. **Busy days were still crammed** (17 Dec 2026). The list above used to go on to 1.1 and 1.08, and a day that
   fitted at none of them was booked at the tightest, 1.08. A 120-patient day never fits, so it was booked at
   about 100% of expected room time and still ended after 20:00: routine waits 16 minutes *longer* than in the
   strong department. The simulation's uncalibrated predictions made it worse (true P50s were 4–10% longer per
   protocol, so P50 × 1.08 was really full). An ablation on seeds 1031–1060, against the strong department on
   high-volume days:

   | | Uncalibrated predictions | Calibrated predictions |
   |---|---|---|
   | Old list (down to 1.08) | wait +16.6 min, long waits +35.2, overtime −287 | +3.4, +6.2, −253 |
   | Floor at 1.15 | +4.1, +9.2, −253 | −2.2, −5.5, −170 |

   With calibration, the price of each step of slack on a 120-patient day (seeds 1001–1030, smart only):

   | Slack | 1.08 | 1.1 | 1.12 | 1.15 | 1.18 | 1.2 | 1.25 |
   |---|---|---|---|---|---|---|---|
   | Average wait (min) | 13.1 | 11.0 | 9.4 | 7.9 | 6.8 | 6.4 | 5.2 |
   | Overtime (min, both rooms) | 111 | 135 | 158 | 198 | 237 | 264 | 329 |

   The strong department: 11.6 min average wait, 403 min overtime. The floor is now 1.15: it guards against
   predictions that run short, as the live model's do before it has calibrated, where anything tighter doubled
   waits; with calibrated predictions it costs about 90 minutes of overtime more than 1.08 for about 5 minutes less
   waiting per patient. That is a judgment call a department may make differently (`DAY_PLAN_SLACKS` in
   `app/core/catalog.py`). The live booking plan now says when a list does not fit and when it will end, so the
   approver can move patients or extend the session
   (`test_a_busy_day_is_not_booked_so_tight_that_routine_waits_double`,
   `test_a_day_that_does_not_fit_tells_the_approver_when_its_plan_ends`). The simulation now predicts with a
   calibration fitted on seeds 1001–1030 (`test_the_simulation_plans_with_a_calibration_fitted_on_separate_days`).
4. **A proposal could show the next patient starting inside an active exam.** The active exam's row ended at
   room-in + P50, while the planner placed the next patient after the exam's phase-based remaining time. This
   showed when an exam ran faster than predicted, or when a scanner had reported its MPPS in progress. The row
   now ends when the planner expects the room to be free (`app/services/schedule.py`). Operationally nothing
   was interrupted: rooms only free when the exam ends.

A fifth problem was in the study itself: the overstated strong baseline described in the correction above
(`test_strong_emergency_reaches_ct_as_fast_as_smart_when_nothing_is_in_the_way` now pins the fix).

## Reproduce

```bash
cd backend
python scripts/benefit_study.py                                   # 200 days per scenario (~25 s, 4 processes)
python scripts/benefit_study.py --days 50 --first-seed 1001 --no-write   # other seeds, print only
python scripts/benefit_study.py --fit-calibration                 # refit the duration calibration (seeds 1001-1030)
```

- API: `GET /api/v1/analytics/benefit` (stored study, any signed-in role) and `POST /api/v1/analytics/benefit/run`
  (`{"days": 2–200, "first_seed": …}`, `analytics:run`; 50 days take about 7 s, 200 days about 25 s).
  Re-running seeds 1–200 through the API returns exactly the stored numbers.
- UI: Digital Twin → *Measured benefit across 200 simulated days per scenario*: scenario and baseline switches,
  headline tiles with 95% intervals, a strip of single days per metric, where the gain over a typical department
  comes from (process changes vs the software), prediction coverage against its targets, the sensitivity table,
  and *Re-run on 50 new days* for roles with `analytics:run`.
- Tests: `app/tests/test_benefit.py` (baselines, downtime, duration bias, coverage, statistics, stored-study
  reproducibility, API) and `src/components/backend/BenefitStudyPanel.test.tsx`.
