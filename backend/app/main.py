"""Smart CT Flow API — FastAPI application (modular monolith)."""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.fhir.router import router as fhir_router
from app.api.v1 import ai, analytics, audit, auth, emergencies, machines, notifications, patients, scheduler, shadow
from app.api.v1 import dicom as dicom_api
from app.api.v1 import cases, department, simulation, transfers
from app.integrations.dicom import server as dicom
from app.core.config import get_settings
from app.core.errors import DomainError
from app.database.session import SessionLocal, get_engine
from app.models import ExaminationOrder, SimState
from app.models.schedule import ImmutableScheduleError
from app.services.shadow import ShadowIsolationError
from app.simulation.engine import engine
from app.websocket.endpoint import router as ws_router
from app.websocket.hub import hub

log = logging.getLogger("smartct")
API = "/api/v1"
DISCLAIMER = ("Prototype using synthetic, pseudonymised data only. Not a clinically validated medical device. "
              "Clinical priorities must be set or approved by authorised staff. GPS, traffic and FHIR exchange are "
              "simulated (mock endpoints), not integrated with a real HIS.")


def init_database() -> None:
    """Create the schema (SQLite dev/test) and load reference + synthetic day if the DB is empty."""
    from app.database.migrate import upgrade_schema
    from app.simulation.scenarios import reset_day, seed_reference

    s = get_settings()
    eng = get_engine()
    if eng.dialect.name == "sqlite" or s.environment != "production":
        upgrade_schema(eng)  # Postgres in production: run `alembic upgrade head`
    with SessionLocal() as db:
        seed_reference(db)
        db.commit()
        has_day = db.get(SimState, 1) is not None and db.scalars(select(ExaminationOrder.id).limit(1)).first() is not None
        if s.seed_on_startup and not has_day:
            log.info("seeding synthetic day (%s patients)", s.daily_patients)
            reset_day(db, scenario="normal", n_patients=s.daily_patients)
        elif has_day:
            from app.services.predictions import recalibrate

            recalibrate(db)
        _restore_active_model(db)
        from app.services.predictions import sync_rooms

        sync_rooms(db)  # the prediction models learn the department's rooms (an added CT-3) before any request


def _restore_active_model(db) -> None:  # noqa: ANN001
    """Re-load the duration model marked active in the registry table (falls back to the baseline)."""
    from pathlib import Path

    from app.ai.duration import load_model, registry
    from app.models import ModelVersion

    mv = db.scalar(select(ModelVersion).where(ModelVersion.name == "duration", ModelVersion.is_active.is_(True)))
    if mv is None:
        return
    try:
        registry.activate(load_model(Path(mv.artifact_path)), mv.id)
        from app.services.local_calibration import sync_active_model

        sync_active_model(db)
        log.info("restored active duration model %s (%s)", mv.version, mv.algorithm)
    except Exception as exc:  # noqa: BLE001 - a missing artifact must not stop the API; stay on the baseline
        log.warning("active model %s could not be loaded (%s); using the baseline model", mv.version, exc)
        mv.is_active = False
        db.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ANN201
    s = get_settings()
    await hub.start(s.redis_url)
    init_database()
    if s.environment != "test":
        engine.start()
    dicom.start_from_settings()
    try:
        yield
    finally:
        dicom.stop()
        await engine.stop()
        await hub.stop()


TAGS = [
    {"name": "auth", "description": "JWT login. Demo users (synthetic): admin, radiologist, radtech, nurse, er.staff, "
                                    "coordinator.a, coordinator.b, analyst."},
    {"name": "queue", "description": "Live queue and complete operations snapshot."},
    {"name": "scheduler", "description": "Immutable schedule versions: CP-SAT preview → human approve/reject → rollback."},
    {"name": "emergencies", "description": "Emergency routing (Case 1 / Case 2 analysis) with mandatory approval."},
    {"name": "transfers", "description": "Hospital A → Hospital B transfers with simulated ambulance GPS and ETA."},
    {"name": "ai", "description": "Duration / ETA prediction, emergency demand forecast, model training."},
    {"name": "shadow", "description": "Shadow Mode — compare AI schedules with operations; never commits."},
    {"name": "fhir (mock)", "description": "FHIR R4-shaped mock adapter (structural validation, mapping)."},
    {"name": "dicom", "description": "CT scanner integration: Modality Worklist and MPPS gateway status (DICOM)."},
]

app = FastAPI(title="Smart CT Flow API", version="1.0.0", lifespan=lifespan, openapi_tags=TAGS,
              description=f"AI-powered CT queue orchestration (2 CT machines).\n\n**{DISCLAIMER}**\n\n"
                          "Real-time updates: WebSocket `/ws/operations`; send `{\"type\":\"auth\",\"token\":\"<JWT>\"}` as the first message (tokens in the URL are refused).",
              swagger_ui_parameters={"persistAuthorization": True})
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origins, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Request-ID"])


@app.middleware("http")
async def request_id(request: Request, call_next):  # noqa: ANN001, ANN201
    rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
    request.state.request_id = rid
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


def _err(status: int, code: str, message: str, details: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "details": details or {}}}, status_code=status)


@app.exception_handler(DomainError)
async def domain_error(_: Request, exc: DomainError) -> JSONResponse:
    return _err(exc.status_code, exc.code, exc.message, exc.details)


@app.exception_handler(StaleDataError)
async def stale(_: Request, exc: StaleDataError) -> JSONResponse:
    return _err(409, "concurrent_modification", "The record was modified concurrently; reload and retry.")


@app.exception_handler(ImmutableScheduleError)
async def immutable(_: Request, exc: ImmutableScheduleError) -> JSONResponse:
    return _err(409, "immutable_schedule_version", str(exc))


@app.exception_handler(ShadowIsolationError)
async def shadow_iso(_: Request, exc: ShadowIsolationError) -> JSONResponse:
    return _err(500, "shadow_isolation", str(exc))


@app.exception_handler(StarletteHTTPException)
async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    codes = {401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed", 409: "conflict",
             429: "rate_limited"}
    resp = _err(exc.status_code, codes.get(exc.status_code, "http_error"), str(exc.detail))
    if exc.headers:
        resp.headers.update(exc.headers)
    return resp


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    errs = [{"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
    return _err(422, "validation_error", "Request validation failed", {"errors": errs})


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled error on %s %s", request.method, request.url.path)
    return _err(500, "internal_error", "Internal server error",
                {"request_id": getattr(request.state, "request_id", None)})


@app.exception_handler(ValueError)
async def value_error(_: Request, exc: ValueError) -> JSONResponse:
    return _err(422, "invalid_value", str(exc))


for r in (auth.router, patients.router, machines.router, scheduler.router, emergencies.router, transfers.router,
          ai.router, notifications.router, analytics.router, shadow.router, simulation.router, audit.router,
          dicom_api.router, department.router, cases.router):
    app.include_router(r, prefix=API)
app.include_router(fhir_router)
app.include_router(ws_router)


@app.get("/health", tags=["system"])
def health() -> dict:
    s = get_settings()
    with SessionLocal() as db:
        st = db.get(SimState, 1)
        db_ok = st is not None
    return {"status": "ok" if db_ok and not engine.last_error else "degraded", "environment": s.environment,
            "clinical_mode": s.clinical_mode,
            "database": get_engine().dialect.name, "redis": hub.redis_live,
            "websocket_clients": hub.connection_count, "engine": {"ticks": engine.ticks, "error": engine.last_error},
            "sim_clock": None if st is None else round(st.sim_minute, 2), "disclaimer": DISCLAIMER}


@app.get(API, tags=["system"])
def api_root() -> dict:
    return {"name": "Smart CT Flow API", "docs": "/docs", "openapi": "/openapi.json", "websocket": "/ws/operations",
            "disclaimer": DISCLAIMER}
