# Smart CT Flow — AI-Powered CT Queue Orchestrator

Hackathon prototype for a two-scanner CT department (≈95 scheduled patients a day): a live
orchestrator dashboard, a "before vs. after" digital twin, and an AI predictor, backed by a FastAPI
operations server with a constraint-programming scheduler, human-approved emergency re-routing,
inter-hospital transfer tracking, and Shadow Mode.

> **Synthetic data only. Not a medical device.** All patients, hospitals, routes and timings are
> synthetic and pseudonymised. Clinical priorities and every schedule change must be set or approved
> by authorised staff. There is **no** real GPS, hospital information system (HIS), traffic feed or
> certified HL7 FHIR integration: the FHIR R4 endpoints are a mock adapter that produces FHIR-shaped
> resources for demonstration. This prototype is not clinically validated.

```
 Browser (React + TS + Vite)                     FastAPI backend (Python 3.12)
 ┌──────────────────────────────┐   REST /api/v1  ┌───────────────────────────────────────────────┐
 │ Live Orchestrator  ──────────┼───────────────▶ │ auth (JWT, 7 roles) · audit · idempotency      │
 │ Digital Twin       ──────────┼── WebSocket ──▶ │ queue engine · prep bays · live sim clock      │
 │ AI Predictor                 │  /ws/operations │ CP-SAT scheduler (OR-Tools) · emergency routing │
 │ offline demo: in-browser DES │                 │ immutable schedule versions + approval          │
 └──────────────────────────────┘                 │ ETA / duration models · forecast · batching     │
                                                  │ transfers + FHIR R4 mock adapter · Shadow Mode  │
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
| Sign-in dialog, role badge, sign-out | `POST /api/v1/auth/login`, `GET /auth/me`; token kept in `sessionStorage` |
| Live view: machine cards, queues, P50/P90 countdowns, KPIs, prep bays | `GET /queue/snapshot` + `snapshot` pushes on `/ws/operations` |
| Connection pill (Live / Reconnecting / Polling) | WebSocket with exponential back-off + jitter; REST polling every 5 s while the socket is down; last state kept with a banner |
| Inject Emergency → routing preview | `POST /emergencies/what-if` (CP-SAT dry run per scanner, nothing saved) |
| Propose Re-Route → Approve & Commit / Reject | `POST /emergencies` (proposal) → `POST /emergencies/{id}/approve` with `expected_active_version` + `Idempotency-Key` |
| Schedule Approvals panel | pending versions from the snapshot; review (`GET /scheduler/plans/{id}`), approve, reject, re-optimize, re-preview a refused emergency proposal |
| Transfer cards + route map | transfers in the snapshot (simulated ambulance position, ETA band, predicted CT-ready); accept / report traffic delay (`transfers:write`) |
| Event log | operational events (`events` in the snapshot + `event` pushes) |
| Notification bell | `GET /notifications`, read / read-all; critical pushes also appear as toasts |
| Digital Twin → *Server validation* | `POST /analytics/simulate` (independent Python DES, traditional vs. smart) |
| AI Predictor → *Live operations models* | `POST /ai/predict/duration`, `GET /ai/forecast/emergencies`, `GET /analytics/process-mining`, `GET /ai/accuracy` |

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
  sums + epistemic term) with per-protocol calibration learned from completed sessions; optional
  quantile gradient boosting (scikit-learn HGB; CatBoost if installed) with registry, activation and
  restore on restart; transfer ETA with reported delays; seasonal Poisson emergency-demand forecast with
  backtest; smart batching (contrast/protocol changeover); notifications with de-duplication,
  update-in-place, retry with back-off, read status and history.
- **Inter-hospital transfers (phase 4).** Request → accept → patient ready → depart → arrive → CT-ready;
  pre-registration, CT buffer reservation, ETA/CT-ready recalculation on traffic reports; FHIR R4-shaped
  `ServiceRequest`, `Task`, `Patient`, `Encounter`, `Observation`, `AuditEvent`, transaction-bundle intake
  and `$validate` (mock adapter — not a certified integration).
- **Shadow Mode.** Runs the optimiser or a full-day replay beside operations on a read-only session guard
  (any write raises); compares outcomes; never commits a schedule.
- **Platform.** 89 REST operations under `/api/v1` (+ `/fhir/r4`, `/health`), WebSocket
  `/ws/operations` (JWT, topics, ping/pong), JWT + 7-role RBAC, audit trail (incl. denied attempts),
  idempotency keys, login rate limiting, request IDs, security headers, Alembic migrations
  (PostgreSQL; SQLite fallback), Redis pub/sub fan-out when configured.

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
| `shadow` | normal day for Shadow Mode comparisons |

```bash
cd backend
python scripts/run_scenarios.py                    # every scenario end-to-end, KPIs table
python scripts/run_scenarios.py multi_emergency --approve-after 3
python scripts/seed.py --scenario high_volume      # seed the configured database
python scripts/train_models.py --samples 6000      # train + evaluate the quantile model (add --activate)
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
Mode isolation (table fingerprints unchanged), transfers, scenarios, and 95 / 120 / 200-patient scale runs.

Frontend: `npm run lint && npm run build`. Browser end-to-end checks (sign-in, live data, emergency
propose → approve across roles, notifications, twin/predictor server panels, server restart →
reconnection, fallback to the offline demo) were run with Playwright during development; that script is
not part of the repository.

## Configuration

See [`backend/.env.example`](backend/.env.example). Key variables: `SMARTCT_DATABASE_URL`,
`SMARTCT_REDIS_URL`, `SMARTCT_JWT_SECRET`, `SMARTCT_DEMO_PASSWORD`, `SMARTCT_CORS_ORIGINS`,
`SMARTCT_SIM_SPEED`, `SMARTCT_SIM_AUTOSTART`, `SMARTCT_OPTIMIZER_TIME_LIMIT_S`, `SMARTCT_PLANNING_QUANTILE`.

## Known limitations

- Synthetic data and a simulated clock throughout; models are trained and evaluated on synthetic data
  only. Quantile coverage is close to, not at, nominal levels (see `GET /api/v1/ai/accuracy`).
- FHIR R4 support is a mock adapter (resource shapes + validation), not a certified interface; no real
  HIS/RIS/PACS, GPS or traffic integration exists.
- CP-SAT runs with a few-second budget and a rolling window (24 jobs) plus a greedy tail; results are
  good but not proven optimal.
- One simulation engine per database (lease-based); horizontal scaling of the API relies on Redis
  fan-out and has not been load-tested.
- The offline demo and the server use different simulation engines, so their numbers differ.
