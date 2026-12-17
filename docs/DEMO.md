# Smart CT Flow — demo runbook

Step-by-step walkthroughs for showing the prototype end to end. Everything is **synthetic and pseudonymised**:
no real patients, hospitals, GPS, traffic data or hospital systems. The generator's shapes (emergency
arrival times, case mix, ages; transfer road length and speed) come from public aggregate statistics, see
[DATA_SOURCES.md](DATA_SOURCES.md). The app is a prototype, not a clinically validated medical device. Clinical priorities and schedule changes are decided by authorised
staff; the system proposes and the people approve.

## 1. Start it

| Setup | Command | Open |
|---|---|---|
| Docker (PostgreSQL + Redis) | `docker compose up --build` | UI http://localhost:8080 · API docs http://localhost:8000/docs |
| Docker on other ports | `SMARTCT_UI_PORT=18080 SMARTCT_API_PORT=18000 docker compose up --build` | UI http://localhost:18080 |
| Local (SQLite) | `cd backend && .venv/bin/uvicorn app.main:app --port 8000`, then `npm run dev` at the repo root | UI http://localhost:5173 |
| Offline demo only | `npm run dev` with no backend running | UI http://localhost:5173 |

All demo accounts share the password `SmartCT-demo-2026` (or `SMARTCT_DEMO_PASSWORD` if you set one).

| Sign in as | To show |
|---|---|
| `er.staff` | registering an emergency (cannot approve it) |
| `radiologist` | approving routing, changing clinical priority |
| `radtech` | approving schedules, machine downtime, rollback, scenario reset, Shadow Mode, handing a room to its scanner (DICOM) |
| `coordinator.a` / `coordinator.b` | referring hospital A / receiving hospital B transfer desk |
| `analyst` | predictions, Shadow Mode, model training (no clinical fields) |

Tip: to start from a known state, sign in as `radtech`, pick a scenario in the **Scenario** selector on the
Live toolbar and press **Reset**. A reset scenario is reproducible: same scenario, seed and start time give
the same day.

## 2. Walkthroughs

### A. Emergency: propose, then approve (role separation)
1. Sign in as `er.staff`. On **Live Orchestrator** press **Inject Emergency**, choose e.g. **Trauma**.
2. The preview shows the recommended scanner, door-to-CT estimate, affected patients and the rationale
   (Case 1 = one room frees clearly earlier; Case 2 = similar finish, decided on scan remaining, changeover,
   transport and P90 risk). Press **Propose Re-Route**: ER staff can propose but the approve button is
   disabled with an explanation.
3. **Sign out**, sign in as `radtech` (or `radiologist`). **Schedule Approvals** lists the proposal:
   **Review**, then **Approve & Commit**. The active schedule version increases (e.g. v3 → v4); scans in
   progress are never interrupted.

### B. Clinical priority (radiologist)
1. Signed in as `radiologist`, open a waiting patient's priority chip (**P3**, **P2**…) in a machine queue.
2. Choose the new priority, give a reason (it is audited) and **Save priority**.
3. The change applies at the next approved re-plan: press **Re-optimize** in Schedule Approvals, then
   approve the proposal.

### C. CT downtime
1. As `radtech`, press **Report downtime** on the CT-1 card, enter a reason, type and expected duration, and
   press **Mark CT-1 down**. The card shows *Out of service*; a downtime re-plan appears for approval —
   no patient moves until it is approved.
2. Approve it in **Schedule Approvals**.
3. Press **Mark CT-1 available** when it is back.

### D. Version history and rollback
1. In Schedule Approvals press **Version history & rollback**.
2. On a superseded version press **Restore**, give a reason, **Confirm restore**. The old sequence is
   restored *as a new version* (history is never rewritten). The server refuses if an emergency waiting for
   a scan would be lost; the reason is shown in the row.

### E. Inter-hospital transfer
1. As `coordinator.a` (referring hospital A) press **New referral** on the Inter-Hospital Transfers card,
   fill in protocol, urgency, mobility, departure and a synthetic clinical summary, and **Send referral**.
2. Sign in as `coordinator.b` (receiving hospital B): select the new transfer and press **Accept transfer**,
   **Patient ready**, **Ambulance departed**. **Report +10 min delay** recalculates ETA and CT-ready.
   The ambulance position, ETA and route are simulated (no GPS). Route length and free-flow speed follow
   OpenStreetMap road routing between real hospitals in one example region; congestion and incidents are
   synthetic.

### F. Shadow Mode (never commits)
1. Open **Digital Twin** and scroll to **Shadow Mode** (needs a signed-in role with `operations:read`; running
   it needs `shadow:run`: radtech, radiologist or analyst).
2. **Live snapshot**: choose a strategy (e.g. **Patient-first**) and **Run shadow**: the current schedule is
   compared with an AI plan on a read-only copy of today's state.
3. **Full-day replay**: traditional vs. smart on the same synthetic cohort, with the prep bay, lane splitting
   and ETA sync toggles.
4. Each result is marked *Not committed* and states the active schedule version, which stays unchanged.

### G. Predictions and how far to trust them
1. Open **AI Predictor**. *Room-time prediction (server)* responds to protocol, contrast, mobility, category
   and machine.
2. **Prediction accuracy** compares predicted and actual room time for patients completed today: P80/P90
   coverage against the 80%/90% targets, flagged *too narrow* when it falls more than 5 points short (once at
   least 30 scans have completed), and how the active model is calibrated.
3. Model training is an API feature for `analyst` (`POST /api/v1/ai/models/train` with `algorithm`
   `sklearn_hgb`, `lightgbm` or `catboost`; the last two need `requirements-ml.txt`). Trained models are
   conformally calibrated on a held-out split; activate one with `activate: true` or
   `POST /ai/models/{id}/activate`.

### H. Offline demo
Stop the backend (or open the UI without one): the app switches to the in-browser simulation and the header
shows *Offline demo*. When a server becomes reachable it offers *Server available · connect*; it never
switches by itself.

### I. A CT scanner over DICOM (worklist + MPPS)
Needs the gateway: start the backend with `SMARTCT_DICOM_ENABLED=true` (details: [DICOM.md](DICOM.md)).
1. As `radtech`, press **Drive CT-2 from its scanner** on the CT-2 card and confirm. The card shows
   *Scanner-driven · CT2*; the simulation no longer starts patients there (a patient already inside finishes).
2. In another terminal, play the CT console:
   `cd backend && python scripts/ct_console_sim.py --ae CT2 --scans 3 --scan-seconds 20 --discontinue 2`.
   It prints its worklist (the approved schedule only), then reports IN PROGRESS and COMPLETED. The card follows:
   scanning, then turnover, then idle *waiting for CT2 to start a scan*.
3. Scan 2 is reported DISCONTINUED: the patient returns to the queue and staff get a notification; the
   console rescans or staff cancel. Nothing is cancelled automatically.
4. `GET /api/v1/dicom/status` (API docs) lists each step and every DICOM message, with patient identity removed.
5. **Room free.** Run `python scripts/ct_console_sim.py --ae CT2 --scans 1 --scan-seconds 2 --lose-end 1`: the
   console starts a scan and never reports its end. Press **+5 min** a few times (or wait): once the scan is 10
   minutes past its P90, the card shows *Scanner overdue* and staff get a notification. Press **Room free** and
   choose *Scan done — room free* (or *Left unscanned — back to the queue*). The room is free in the plan; the
   exam's room time is not recorded, so it does not feed the predictions.
6. Press **Return CT-2 to the simulation** to hand the room back (refused while a scan is IN PROGRESS and not
   released).

Say it plainly when presenting: this was tested with the dcm4che, dcmtk and pynetdicom toolkits, not with a
real scanner.

### J. Measured benefit and how sure we are
1. Open **Digital Twin** and scroll to **Measured benefit across 200 simulated days per scenario** (any
   signed-in role). It starts on the conservative comparison: a *strong* traditional department that already
   has a prep bay, moves patients to an idle room, sends pre-alerted emergencies straight to CT and registers
   transfers from the referral call, so the difference is what the software adds (mostly overtime; 3–5 min of
   routine waiting; about 1.4 min of emergency door-to-CT).
2. The three tiles give the mean difference per day with its 95% interval and the share of days smart was
   better. Switch **High volume** to show the busy-day trade-off (shorter waits, but about 200 minutes of overtime
   across both rooms where the strong department has about 380), and **Typical traditional** for
   the larger gap against a department without those process changes. The table *Where the gain over a typical
   department comes from* splits that gap into process changes (no software) and the software on top.
3. Each table row has a strip of single days (dots) with the 95% interval of the mean (bar) and zero (dashed);
   hover or focus it for the numbers. The last row counts routine patients pushed back more than 5 minutes by the
   day's emergencies. Below: how often the P80/P90 predictions held against their targets, and what happens if
   real durations run 10% shorter or 20% longer than predicted (20% longer: routine waits become worse).
4. **Re-run on 50 new days** (`analytics:run`: radtech, radiologist, analyst) simulates every scenario again on
   fresh seeds in about 7 seconds; **Show the stored 200-day study** goes back. Method and full results:
   [BENEFIT.md](BENEFIT.md).

### K. Pre-alert, CT readiness and the emergency board
1. Choose the **prealert** scenario in the Live toolbar and **Reset** (or, as `er.staff`, **Inject Emergency** →
   *Pre-alert (on the way)*, ETA 20 min, *Ambulance (1669)*, untick *IV line in place*). The proposal is routed
   for the expected arrival and lists the open readiness items.
2. As `radiologist` or `radtech`, approve it: the toast says the room is *held for arrival ~HH:MM* and the CT
   team gets a briefing notification. On the **Emergency board** the case shows *Pre-alert · ambulance*,
   *room held*, the ETA countdown and its checklist.
3. Press **Done** on *IV line* (the crew placed it on the way): the predicted door-to-CT drops. For a pulmonary
   embolism, whose pathway waits for kidney function, a `radiologist` can **Waive** that wait with a reason.
4. **ETA +5 min** moves the arrival; **Arrived** starts the door-to-CT clock (the simulation also brings the
   patient, a little early or late). **Stand down** with a reason releases the room.
5. The target strip above the board counts today's door-to-CT against the target (25 min by default) and flags
   waiting cases predicted to miss it.

Say it plainly: nothing is connected to an ambulance or EMS system; in the simulation a pre-alert alone gains
little, and doing the readiness work before arrival gains most (`docs/HOSPITAL_FIT.md`, section 8).

### L. Fit to your hospital
1. Open **AI Predictor** and scroll to **Fit to your hospital**. As `radiologist`, set *Closes* to 16:00 and save;
   **Re-optimize** in Schedule Approvals now counts work after 16:00 as overtime, and **Reset** books the new day
   aiming to end by 15:30. Set it back to 20:00 afterwards.
2. As `radtech`, untick *CT staff on site* for CT-2 and save: an emergency's routing preview now adds the 3-minute
   call-in for CT-2. Hours and targets are read-only for this role.
3. Every change is versioned (two people saving at once: the second is refused and reloads) and audited
   (`GET /api/v1/audit?action=machine.settings` or `department.settings`).
4. **Add a CT room.** As `radiologist` (or `admin`), fill **Add a CT room**: *Room id* `CT-3`, a name, *Works like*
   Complex, *Scanner AE title* `CT3`, then **Add room**. It appears in the rooms list and on the live view. Press
   **Re-optimize** in Schedule Approvals and approve: CT-3 gets its own queue and the simulation scans in it.
   **Remove CT-3** works only while it is unused; once it has history, take it out of service instead. To get back
   to two rooms after using it, **Reset** the day and then remove it.
5. **Tune predictions with your own room times.** As `analyst`, press **Use the synthetic example** (or choose a
   CSV export): the card shows how many rows were used, the fit on the earlier 70% and the check on the later 30%
   (typical error, bias, P80/P90 coverage, today's model vs with your data). **Apply to predictions** makes it the
   starting point of live recalibration; **Stop using it** removes it. A file with an HN or name column is
   refused. Say it plainly: the example is a made-up department, and in the demo the simulated patients do not
   follow it.

## 3. Automated checks

```bash
npm test                                       # frontend unit tests (Vitest)
npm run lint && npm run build
cd backend && SMARTCT_ENVIRONMENT=test .venv/bin/python -m pytest -q
cd backend && python scripts/run_scenarios.py  # every scenario end to end: KPIs + prediction coverage
cd backend && python scripts/benefit_study.py  # 200 days per scenario, smart vs two baselines (docs/BENEFIT.md)
```

Browser checks (headless Chromium via `playwright-core`; first run `npx playwright-core install chromium-headless-shell`):

```bash
E2E_BASE=http://localhost:5173/ npm run e2e:backend   # walkthroughs A–G and J against a running backend
E2E_BASE=http://localhost:5173/ npm run e2e:a11y      # axe-core WCAG 2.2 A/AA on every view
SMARTCT_API_URL=http://localhost:9 npx vite --port 5174 &
E2E_BASE=http://localhost:5174/ npm run e2e:demo      # the 14 offline-demo acceptance checks
```

`e2e:backend` resets the server to the `normal` scenario first, so do not run it against a server someone
is using.

Interoperability against independent tools (local Docker; details and results in
[DATA_SOURCES.md](DATA_SOURCES.md)):

```bash
docker run -d --rm --name smartct-hapi -p 127.0.0.1:18090:8080 hapiproject/hapi:latest
cd backend && python scripts/fhir_interop_check.py --api http://localhost:8000 --synthea <synthea fhir/ folder>
python scripts/mine_event_log.py --sepsis      # real anonymised event log through the XES import
```

DICOM against dcm4che and dcmtk (gateway on, backend running; image set-up in [DICOM.md](DICOM.md)). It pauses
the simulation, hands CT-1 to its scanner and back, and resumes:

```bash
cd backend && python scripts/dicom_interop_check.py --api http://localhost:8000
```

## 4. Accessibility: what still needs a person

axe finds only part of WCAG issues. Before a pilot, check by hand: a full keyboard-only walkthrough of A–G,
VoiceOver (macOS) or NVDA (Windows) reading of the approval dialog, toasts and queue, 200% zoom and
320 px width reflow, and reduced-motion preferences.
