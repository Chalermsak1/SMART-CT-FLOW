# Smart CT Flow — AI-Powered CT Queue Orchestrator

Hackathon prototype for a two-scanner CT department (≈95 scheduled patients a day): a live
orchestrator dashboard, a "before vs. after" digital twin, and an AI predictor, backed by a FastAPI
operations server with a constraint-programming scheduler, human-approved emergency re-routing,
inter-hospital transfer tracking, and Shadow Mode.

> **Synthetic data only. Not a medical device.** All patients, hospitals, routes and timings are
> synthetic and pseudonymised. Clinical priorities and every schedule change must be set or approved
> by authorised staff. There is **no** real GPS, hospital information system (HIS), traffic feed or
> certified HL7 FHIR integration: the FHIR R4 endpoints are a mock adapter that produces FHIR-shaped
> resources for demonstration. The DICOM worklist / MPPS gateway speaks standard DICOM and was tested with
> the dcm4che, dcmtk and pynetdicom toolkits, **not with a real CT scanner**. This prototype is not
> clinically validated.

```
 Browser (React + TS + Vite)                     FastAPI backend (Python 3.12)
 ┌──────────────────────────────┐   REST /api/v1  ┌───────────────────────────────────────────────┐
 │ Live Orchestrator  ──────────┼───────────────▶ │ auth (JWT, 7 roles) · audit · idempotency      │
 │ Digital Twin       ──────────┼── WebSocket ──▶ │ queue engine · prep bays · live sim clock      │
 │ AI Predictor                 │  /ws/operations │ CP-SAT scheduler (OR-Tools) · emergency routing │
 │ offline demo: in-browser DES │                 │ immutable schedule versions + approval          │
 └──────────────────────────────┘                 │ ETA / duration models · forecast · batching     │
                                                  │ transfers + FHIR R4 mock adapter · Shadow Mode  │
 CT console (DICOM) ── MWL C-FIND, MPPS ────────▶ │ DICOM gateway: Modality Worklist + MPPS (SCP)   │
                                                  └──────────────┬───────────────┬────────────────┘
                                                        PostgreSQL / SQLite    Redis (optional fan-out)
```

## Quick start

### Docker (PostgreSQL + Redis + API + UI)

```bash
docker compose up --build
```

- UI: http://localhost:8080 (nginx serves the build and proxies `/api`, `/ws`, `/fhir`)
- API docs (OpenAPI): http://localhost:8000/docs · health: http://localhost:8000/health

If 8000/8080 are taken: `SMARTCT_UI_PORT=18080 SMARTCT_API_PORT=18000 docker compose up --build`.

The backend runs `alembic upgrade head`, seeds reference data and one synthetic day (clock fast-forwarded
to 13:30, running at 10× simulated speed). For anything shared, create a `.env` next to
`docker-compose.yml` with at least `SMARTCT_JWT_SECRET` (≥ 32 chars), `SMARTCT_DEMO_PASSWORD` and
`POSTGRES_PASSWORD`. Without `SMARTCT_JWT_SECRET`, compose generates a development secret once into the
`state` volume (`SMARTCT_JWT_SECRET_FILE`) so a backend restart does not sign users out. With
`SMARTCT_ENVIRONMENT=production` the API refuses to start without a provided JWT secret (variable or existing
file) or with the published demo password.

### Local, without Docker (SQLite)

```bash
# backend
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp .env.example .env                       # SQLite by default; set SMARTCT_JWT_SECRET for stable tokens
.venv/bin/uvicorn app.main:app --port 8000 # creates ./smartct.db and seeds a synthetic day

# frontend (another terminal, repo root)
npm install
npm run dev                                # http://localhost:5173 — proxies /api, /ws, /fhir to :8000
```

Point the dev proxy elsewhere with `SMARTCT_API_URL=http://host:port npm run dev`, or build the UI
against a remote API with `VITE_API_BASE=https://api.example npm run build`.

### Offline demo (no backend)

Run only the frontend (`npm run dev`, or open a static build). If `/health` is unreachable the app
switches to the **offline demo**: the original in-browser discrete-event simulation drives all three
tabs. The header shows *Offline demo*; when a server becomes reachable it offers *Server available ·
connect* (it never switches by itself).

## Demo accounts (synthetic)

All accounts share `SMARTCT_DEMO_PASSWORD` (default `SmartCT-demo-2026`; change it for any shared
deployment).

| Username | Role | Typical use |
|---|---|---|
| `radtech` | radiologic technologist (chief radiographer) | operate queue, approve schedules, control the simulation |
| `radiologist` | radiologist | set clinical priority, approve emergency routing |
| `er.staff` | ER staff | register emergencies (cannot approve them) |
| `nurse` | nurse | prep-bay tasks |
| `coordinator.b` / `coordinator.a` | transfer coordinator (receiving B / referring A) | accept and track transfers |
| `analyst` | analyst | pseudonymised analytics, Shadow Mode, model training (no clinical fields) |
| `admin` | administrator | everything incl. users and audit |

## What the UI does with the server

| UI | Backend |
|---|---|
| Sign-in dialog, role badge, sign-out | `POST /api/v1/auth/login` (`session: "cookie"`), `GET /auth/me`, `POST /auth/logout`; the session token is in an HttpOnly cookie the page cannot read, and every change request carries the session's CSRF token |
| Live view: machine cards, queues, P50/P90 countdowns, KPIs, prep bays | `GET /queue/snapshot` + `snapshot` pushes on `/ws/operations` |
| Connection pill (Live / Reconnecting / Polling) | `/ws/operations`: the client sends `{"type":"auth","token":…}` as its first message (a token in the URL is refused with close code 4400, missing/invalid auth closes with 4401); exponential back-off + jitter; REST polling every 5 s while the socket is down; last state kept with a banner |
| Inject Emergency → routing preview | `POST /emergencies/what-if` (CP-SAT dry run per scanner, nothing saved); *Pre-alert (on the way)* with an expected arrival, the alert's source and what is known of CT readiness |
| Emergency board + target strip | today's emergencies (`emergencies` and `kpis.targets` in the snapshot): held room and ETA countdown, CT-readiness checklist (**Done**, radiologist **Waive** of the eGFR wait), **Arrived**, **ETA +5 min**, **Stand down** (`POST /emergencies/{id}/arrived`, `/eta`, `/readiness/{kind}`, `/stand-down`); door-to-CT against the department's target |
| Propose Re-Route → Approve & Commit / Reject | `POST /emergencies` (proposal) → `POST /emergencies/{id}/approve` with `expected_active_version` + `Idempotency-Key` |
| Schedule Approvals panel | pending versions from the snapshot; review (`GET /scheduler/plans/{id}`), approve, reject, re-optimize, re-preview a refused emergency proposal |
| Version history & rollback | `GET /scheduler/plans`; **Restore** a superseded version as a new version with a reason (`POST /scheduler/plans/{id}/rollback`, `scheduler:approve`) |
| Machine card: Report downtime / Mark available | `PUT /machines/{id}/status` with the machine row version; returns the downtime re-plan, which still needs approval (`machines:write`) |
| Machine card: *Scanner overdue* / **Room free** | a scanner-driven room whose scanner never reported the end: `scanner.release` / `overdue_min` in the snapshot; `POST /machines/{id}/release` (scanned, or left unscanned → back to the queue; `machines:write`) |
| Queue priority chip (P1–P3) | `PUT /examinations/{id}/priority` with an audited reason (`exams:priority`, radiologist); applies at the next approved re-plan |
| Transfer cards + route map | transfers in the snapshot (simulated ambulance position, ETA band, predicted CT-ready); **New referral** (`POST /transfers`, hospitals from `GET /transfers/hospitals`), accept, patient ready, ambulance departed, report traffic delay (`transfers:write`) |
| Event log | operational events (`events` in the snapshot + `event` pushes) |
| Notification bell | `GET /notifications`, read / read-all; critical pushes and staff-facing warnings also appear as toasts (patient-facing OPD/IPD updates stay in the list) |
| Digital Twin → *Server validation* | `POST /analytics/simulate` (independent Python DES, traditional vs. smart) |
| Digital Twin → *Measured benefit* | `GET /analytics/benefit` (stored 200-day study: smart vs a strong and a typical traditional department per scenario, 95% intervals, single days, prediction coverage, sensitivity) and `POST /analytics/benefit/run` (fresh seeds, `analytics:run`) |
| Digital Twin → *Shadow Mode* | `POST /shadow/run` (live snapshot: current schedule vs. AI plan by strategy; full-day replay: traditional vs. smart) and `GET /shadow/results`; marked *Not committed*, active version shown unchanged |
| AI Predictor → *Fit to your hospital* | opening hours and emergency targets (`GET`/`PUT /department/settings`, `department:settings`); each room's ED transport time, staff on site, injector priming, weight limit, ICU (`GET /machines`, `PUT /machines/{id}/settings`, `machines:write`); **Add a CT room** that works like its lane's reference room, and remove one that was never used (`POST /machines`, `DELETE /machines/{id}`, `department:settings`); **Tune predictions with your own room times**: a CSV of past room times without identifiers, checked on its later 30% (`POST /ai/calibration-import/preview`, `analytics:run`) and applied as the starting point of live recalibration (`/apply`, `DELETE /active`, `ai:train`) |
| AI Predictor → *Live operations models* | `POST /ai/predict/duration`, `GET /ai/forecast/emergencies`, `GET /analytics/process-mining`, `GET /ai/accuracy` (live P80/P90 coverage against the 80/90% targets and how the active model is calibrated) |

Buttons a role may not use are disabled with an explanation; the server enforces the same RBAC
(403) and audits denials.

## Backend features

- **Queue engine (phase 1).** OPD / IPD / ICU / ER / transfer patients; CT-1 fast-track (64-slice) and
  CT-2 complex lane; external prep tasks (check-in, screening, eGFR, gown, IV in 3 prep bays) never
  count as room time; per-patient P50/P80/P90 room-occupancy estimates; live simulated clock driven by
  hidden synthetic "truth" so predictions are genuinely tested.
- **Emergency routing (phase 2).** Case 1 (one room frees clearly earlier) / Case 2 (similar finish →
  compare remaining scan, changeover, transport, in-room setup, staff readiness, P90 risk). Queue-aware:
  emergencies already scheduled keep their place. OR-Tools CP-SAT with lexicographic objectives
  (emergency door-to-CT first, then weighted wait / changeover / disruption / overtime), warm-started
  from a complete greedy hint on the solver's integer grid. Active scans are never interrupted (locked);
  proposals are immutable versions that need human approval; optimistic concurrency
  (`expected_active_version`, row-versioned head); rollback. When approving one version expires other
  proposals, an emergency's routing is automatically re-proposed and any patient left outside the active
  schedule (e.g. a just-accepted transfer) gets a covering re-plan — both still await human approval, so
  no patient silently drops out of the queue.
- **Prediction & optimisation (phase 3).** Transparent component baseline (Fenton–Wilkinson log-normal
  sums + epistemic term) with per-protocol median calibration and conformal P80/P90 spread factors
  refitted from completed sessions; optional quantile gradient boosting (scikit-learn HGB by default;
  LightGBM or CatBoost with `pip install -r requirements-ml.txt`, or `SMARTCT_ML_EXTRAS=true` for the Docker
  image) with split-conformal calibration on a held-out set, registry, activation and restore on restart; transfer ETA with reported delays; seasonal Poisson emergency-demand forecast with
  backtest; smart batching (contrast/protocol changeover); notifications with de-duplication,
  update-in-place, retry with back-off, read status and history.
- **Inter-hospital transfers (phase 4).** Request → accept → patient ready → depart → arrive → CT-ready;
  pre-registration, CT buffer reservation, ETA/CT-ready recalculation on traffic reports; FHIR R4-shaped
  `ServiceRequest`, `Task`, `Patient`, `Encounter`, `Observation`, `AuditEvent`, transaction-bundle intake
  and `$validate` (mock adapter — not a certified integration).
- **CT scanners over DICOM.** Optional gateway (pynetdicom) serving the Modality Worklist (C-FIND) and
  Modality Performed Procedure Step (N-CREATE / N-SET). Any room can be handed from the simulation to its
  scanner: the console's worklist is the approved schedule only, and MPPS IN PROGRESS / COMPLETED /
  DISCONTINUED drive the room, with the active scan locked like any other. Unscheduled scans keep the room busy
  and alert staff; discontinued scans go back to staff; a scan whose end never comes is flagged and staff release
  the room with **Room free** (its room time is then not used for calibration). Tested with dcm4che, dcmtk and pynetdicom, not with a
  real scanner. See [`docs/DICOM.md`](docs/DICOM.md).
- **Fitting to a hospital.** Pre-arrival alerts from an ambulance crew or a referring hospital: routing for the
  expected arrival, the room held only after approval, staff called in during the journey, a briefing to the CT
  team, ETA updates, arrival and stand-down. A CT-readiness checklist per emergency (contrast screen, kidney
  function where the pathway waits for it, IV line) whose open items delay the release in routing and planning.
  An emergency board with today's door-to-CT against the department's targets. Opening hours that drive the
  planner's overtime, the utilisation KPI and the day's booking; each room's local facts (ED transport time,
  staff on site, injector, weight limit, ICU), and adding a CT room (a copy of its lane's reference room that
  joins the plan once a re-optimisation using it is approved). An import of the department's own past room times (CSV, identifier
  columns refused, only aggregates kept) that is fitted on the earlier 70%, checked on the later 30% and, once an
  authorised user applies it, becomes the starting point of live recalibration. All versioned and audited. See
  [`docs/HOSPITAL_FIT.md`](docs/HOSPITAL_FIT.md).
- **Benefit evaluation.** Smart vs two traditional baselines (a typical department, and a strong one credited with
  every process change that needs no software: prep bay, an idle room helping, pre-alerted emergencies sent straight
  to CT, transfers registered from the referral call) on the same synthetic patients, 200 days per scenario (normal,
  high volume, CT down, many emergencies). It reports 95% intervals, the share of days better, the spread of single
  days, how much of the gain over a typical department is process change and how much is the software, P80/P90
  coverage and a ±duration-error sensitivity check. The study is stored and re-checked against the code by a test.
  See [`docs/BENEFIT.md`](docs/BENEFIT.md).
- **Shadow Mode.** Runs the optimiser or a full-day replay beside operations on a read-only session guard
  (any write raises); compares outcomes; never commits a schedule.
- **Platform.** 102 REST operations under `/api/v1`, 9 FHIR R4 operations and `/health`; WebSocket
  `/ws/operations` (JWT in the first message — never in the URL, topics, ping/pong), JWT + 7-role RBAC, audit trail (incl. denied attempts),
  idempotency keys, login rate limiting, request IDs, security headers, Alembic migrations
  (PostgreSQL; SQLite fallback), Redis pub/sub fan-out when configured (with per-process client presence,
  so the engine process keeps pushing snapshots and delivering notifications to clients of other processes).

## Scenarios

`POST /api/v1/simulation/reset {"scenario": …}` (or the scenario picker in the Live toolbar) loads:

| Scenario | What happens |
|---|---|
| `normal` | 95 patients, 2 morning emergencies, 5 transfers |
| `high_volume` | 120 scheduled patients |
| `uneven` | contrast-heavy cohort overloads the complex lane |
| `emergency_case1` / `emergency_case2` | a stroke arrives when one room frees clearly earlier / both finish at similar times |
| `multi_emergency` | stroke, trauma and PE within 7 minutes (each needs approval) |
| `delayed_transfer` | ambulance hits an 18-min traffic hold; ETA, CT-ready and notifications update |
| `machine_downtime` | CT-1 down ~40 min; downtime re-plan proposed for approval |
| `prealert` | an ambulance announces a suspected stroke 15 min ahead; the IV line is still needed on arrival |
| `shadow` | normal day for Shadow Mode comparisons |

```bash
cd backend
python scripts/run_scenarios.py                    # every scenario end-to-end, KPIs table
python scripts/run_scenarios.py multi_emergency --approve-after 3
python scripts/seed.py --scenario high_volume      # seed the configured database
python scripts/train_models.py --samples 6000      # train + evaluate the quantile model (add --activate)
python scripts/benefit_study.py                    # smart vs traditional, 200 days per scenario (docs/BENEFIT.md)
python scripts/prealert_effect.py --seeds 20       # what a pre-alert changes, paired days (docs/HOSPITAL_FIT.md)
python scripts/load_test.py --api http://localhost:18101 --api http://localhost:18102 --clients 200  # multi-process
```

### Open data (realism and interoperability)

The synthetic generator is shaped by aggregate statistics from public data, and the interfaces are checked
against independent open-source tools. Details, licences and results: [`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md).

```bash
pip install -r requirements-data.txt               # offline tooling only (pandas, pyosmium)
python scripts/derive_nhamcs_profile.py            # CDC NHAMCS 2016-2019 → emergency timing, mix, ages
python scripts/derive_road_profile.py --osrm-version v26.11.0  # OpenStreetMap + local OSRM → detour, speed
python scripts/fhir_interop_check.py --synthea …   # Synthea patients in, HAPI FHIR validator on everything out
python scripts/mine_event_log.py --sepsis          # 4TU Sepsis Cases log through the XES/CSV event-log import
python scripts/dicom_interop_check.py --api …      # dcm4che + dcmtk against the DICOM gateway (docs/DICOM.md)
```

`run_scenarios.py` simulates the human approver (`--approve-after N` minutes, `-1` = never) and says so in
the audit comment.

## Tests

```bash
cd backend && SMARTCT_ENVIRONMENT=test .venv/bin/python -m pytest -q
```

Covers queue allocation, Case 1 / Case 2 routing, CP-SAT vs. greedy under short time limits, active-scan
protection, immutable versions / approval / rollback / idempotency, re-planning of emergency and transfer
proposals invalidated by another approval, RBAC and API security, predictions and calibration, notifications + WebSocket, FHIR, Shadow
Mode isolation (table fingerprints unchanged), transfers, scenarios, 95 / 120 / 200-patient scale runs, the
DICOM worklist / MPPS workflow (including real DICOM associations over TCP) and Room free, pre-arrival alerts
(routing for the arrival, room hold, readiness, ETA, stand-down, targets), department hours and room settings, a
third CT room (planned, scanned in, routed to, replayed by Shadow Mode, removable only while unused), browser
sessions (HttpOnly cookie, CSRF token, WebSocket origin check),
the room-time import (identifier refusal, later-data check, live recalibration from it), schema upgrades of an existing
database (and, with `SMARTCT_TEST_POSTGRES_URL` pointing at a disposable PostgreSQL, the migrations on an empty
one), and the benefit study (baselines, CT downtime, prediction error, coverage, interval statistics, and that the
stored study still matches the code).

Frontend: `npm test` (Vitest + Testing Library: WebSocket client, approval/rollback, Shadow Mode,
downtime, priority and transfer controls, accuracy card, emergency board, Room free, Fit to your hospital,
tab loading, chart data vs. simulation),
`npm run lint && npm run build`.

Browser end-to-end checks (headless Chromium through `playwright-core`; install it once with
`npx playwright-core install chromium-headless-shell`). See [`docs/DEMO.md`](docs/DEMO.md) for set-up:

| Script | Checks |
|---|---|
| `npm run e2e:backend` | sign-in, live data, emergency propose → approve across roles, pre-alert → held room → readiness → stand-down, clinical priority, downtime re-plan, rollback, notifications, Shadow Mode, benefit study (intervals, coverage, live re-run), transfer referral workflow, predictor panels, room settings, the room-time import check, adding and removing a CT room, optional server restart → reconnection (`E2E_STOP_CMD` / `E2E_START_CMD`), offline fallback |
| `npm run e2e:a11y` | axe-core WCAG 2.0–2.2 A/AA rules on the sign-in dialog and every view, server mode and offline demo |
| `npm run e2e:demo` | the 14 frontend acceptance checks in the offline demo |

CI: [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs the backend tests (with a Redis service),
frontend lint / type check / unit tests / build, and the three browser suites against a live backend.

## Configuration

See [`backend/.env.example`](backend/.env.example). Key variables: `SMARTCT_DATABASE_URL`,
`SMARTCT_REDIS_URL`, `SMARTCT_JWT_SECRET`, `SMARTCT_DEMO_PASSWORD`, `SMARTCT_CORS_ORIGINS` (also the UI origins
whose WebSocket may use the session cookie), `SMARTCT_SESSION_COOKIE_SECURE` (default: on in production, so serve
the UI over HTTPS there),
`SMARTCT_SIM_SPEED`, `SMARTCT_SIM_AUTOSTART`, `SMARTCT_OPTIMIZER_TIME_LIMIT_S`, `SMARTCT_PLANNING_QUANTILE`,
`SMARTCT_OPTIMIZER_DETERMINISTIC` (same input → same plan under any CPU load; on by default only in the test
environment), `SMARTCT_DICOM_ENABLED` / `_PORT` / `_AE_TITLE` / `_ALLOWED_AETS` (the scanner gateway), `SMARTCT_SYNTHETIC_PROFILE` (`empirical`, the default, uses the public-data profiles;
`builtin` restores the original hand-set generator exactly), and for Docker builds `SMARTCT_ML_EXTRAS=true`
(LightGBM + CatBoost).

## Known limitations

- Synthetic data and a simulated clock throughout; models are trained and evaluated on synthetic data
  only. Emergency timing, mix and ages follow US emergency-department statistics (NHAMCS) and transfer
  routes follow OpenStreetMap road routing in one example region; neither is the deploying hospital's own
  data, and there is no traffic data (congestion and incidents are synthetic). After calibration, coverage on synthetic data is near nominal: trained models 0.80–0.81 (P80) and
  0.90–0.91 (P90) on 3,000 fresh samples; the live baseline 76–80% / 90–95% over full simulated days. Real
  data could behave differently — watch *Prediction accuracy* (`GET /api/v1/ai/accuracy`).
- The measured benefit (`docs/BENEFIT.md`) is simulation output on synthetic data, against traditional
  departments that are themselves models; its 95% intervals cover variation between simulated days, not how
  well the model matches a real department. Most of the gain over a typical department comes from process changes
  a department can make without software (15 of the 16.5 minutes of emergency door-to-CT on a normal day). Against
  a strong department that has them, the software's own effect is mainly on overtime (none on normal days, 73 vs
  378 minutes on high-volume days); emergencies reach CT about 1.3 minutes sooner (better on 71–78% of days); routine
  waits are about 3 minutes shorter on normal days but 16 minutes *longer* on high-volume days, and that gain
  reverses if real durations run 20% longer than predicted. An earlier version of the study overstated the
  emergency gain as about 10 minutes (corrected 16 Dec 2026; see the note in `docs/BENEFIT.md`). The simulation
  plans with the uncalibrated baseline model, whose P80/P90 ranges held 69% / 84% of the time.
- Pre-alerts are typed in by staff: no ambulance, GPS or EMS system is connected, and the ETA error is synthetic.
  In the live simulation a pre-alert alone shortened door-to-CT by a median 0.4 min (better on 11 of 18 paired
  days, once 6 min worse); with the IV line and screen done before arrival by 8.4 min, a gain that comes mostly from
  that process change rather than the software (`docs/HOSPITAL_FIT.md`). Holding the room on the routine patient's
  P90 instead of its median was tested and dropped: no measurable emergency gain, 2–4 min more empty room per
  pre-alert. Which pathways wait for kidney function is
  a demonstration protocol setting. Opening hours do not change the benefit study or the synthetic arrival windows,
  and an added CT room is live everywhere but the benefit study, the Digital Twin, Shadow Mode's whole-day replay
  and the offline demo, which model the two reference rooms; a trained model predicts an added room as its lane's
  reference room. The room-time import has been
  tried only on synthetic exports. It adjusts a trained quantile model only for the version that was in use when
  the file was checked, and a trained model's adjustment does not learn from live sessions.
- FHIR R4 support is a mock adapter, not a certified interface. Its resources pass the HAPI FHIR R4
  validator with no errors and it accepts Synthea-generated patients, but no real HIS/RIS/PACS, HL7 v2,
  GPS or traffic integration exists.
- The DICOM gateway (Modality Worklist + MPPS) passes checks with dcm4che, dcmtk and pynetdicom but has
  never talked to a real CT scanner; vendor consoles differ and need a site test. Room-out after a scan is
  estimated (MPPS has no such event), there is no TLS (AE-title allow-list and loopback binding only), and no
  images, PACS or RIS orders. Details in [`docs/DICOM.md`](docs/DICOM.md).
- CP-SAT runs with a few-second budget and a rolling window (24 jobs) plus a greedy tail; results are
  good but not proven optimal. With a wall-clock budget (the default outside tests) two runs on the same
  input can return different, equally valid plans under different CPU load; set
  `SMARTCT_OPTIMIZER_DETERMINISTIC=true` for reproducible demos.
- One simulation engine per database (lease-based). Several API processes can share PostgreSQL + Redis:
  `scripts/load_test.py` with two processes on one laptop (synthetic day, not a capacity guarantee) kept
  200 WebSocket clients on live snapshots (~0.9/s, worst gap 1.3 s, none starved), delivered 4,000/4,000
  cross-process events (p50 70 ms, p95 ≈ 320 ms) and served 49 HTTP requests/s. `GET /queue/snapshot` costs
  ≈ 39 ms of one process (27 queries ≈ 13 ms; the rest is loading ≈ 1,200 ORM rows and computing KPIs), so a
  process serves ≈ 25 per second and more concurrent callers queue (p50 ≈ 0.2 s at 8, ≈ 0.85 s at 32). The
  UI fetches it on load and after the user's own actions, and polls it every 5 s only while its WebSocket is
  down (otherwise snapshots are pushed). If many clients lose the WebSocket at once, add processes or cache
  it per engine tick. Writes racing the engine tick in another
  process can return 409 *modified concurrently*: nothing is overwritten, the UI shows the conflict and the
  user re-checks and retries (no automatic retry; the load-test script does retry); within one process a
  lock serialises them. The Docker image runs one process by default.
- The offline demo and the server use different simulation engines, so their numbers differ.
- Browser sessions use an HttpOnly, SameSite=Strict cookie (Secure and `__Host-` named in production, which
  therefore needs HTTPS), so script injected into the page cannot read the token; changes also need the session's
  CSRF token, because other ports on the same host count as the same site. Injected script could still act
  within the open page, which the UI image's strict Content-Security-Policy (same-origin scripts and connections
  only, no inline script, no framing) makes hard. Tokens are not revocable before they expire (8 h): signing out
  deletes the cookie, but there is no server-side session list. Scripts and API clients still use bearer
  tokens.
- Accessibility: axe-core (WCAG 2.0–2.2 A/AA) passes on every view, and six colour tokens were darkened
  for 4.5:1 text contrast (`--color-subtle`, `--color-muted`, `--color-primary`, `--color-success`,
  `--color-warning`, `--color-teal` in `src/index.css`). Automated rules cover only part of WCAG; screen
  reader (VoiceOver/NVDA) and keyboard-only passes are manual and listed in `docs/DEMO.md`.
