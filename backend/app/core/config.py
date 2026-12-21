"""Application settings — all secrets and environment-specific values come from env vars.

Prefix: ``SMARTCT_`` (e.g. ``SMARTCT_DATABASE_URL``). See ``.env.example``.
"""

from __future__ import annotations

from typing import Literal

import os
import secrets
import warnings
from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_DEMO_PASSWORD = "SmartCT-demo-2026"  # published in README; refused in production


def _load_or_create_secret(path: Path, *, create: bool) -> str:
    """Read a secret file; if missing and `create`, write a new random secret readable only by this user."""
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        if not create:
            return ""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:  # another process won the race
        return path.read_text().strip()
    with os.fdopen(fd, "w") as fh:
        fh.write(secrets.token_urlsafe(48))
    return path.read_text().strip()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SMARTCT_", env_file=".env", extra="ignore")

    app_name: str = "Smart CT Flow API"
    environment: str = Field(default="development", pattern="^(development|test|production)$")

    # Persistence ---------------------------------------------------------------
    database_url: str = "sqlite:///./smartct.db"
    redis_url: str | None = None  # optional fan-out for multi-worker WebSocket

    # Security ------------------------------------------------------------------
    jwt_secret: str = ""
    # Optional file holding the secret (e.g. on a Docker volume). Outside production it is generated once and
    # reused, so restarts do not sign everyone out; in production it must already exist (or set jwt_secret).
    jwt_secret_file: str | None = None
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 480
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173"]
    ws_require_auth: bool = True
    # Browser sessions live in an HttpOnly cookie. Unset = Secure (HTTPS only, "__Host-" name) in production,
    # plain over http in development and test.
    session_cookie_secure: bool | None = None
    demo_password: str = DEFAULT_DEMO_PASSWORD  # used only by the synthetic seed

    # Hospital operations ---------------------------------------------------------
    hospital_tz: str = "Asia/Bangkok"
    daily_patients: int = 95
    operating_start_min: int = 8 * 60  # 08:00 hospital time
    operating_hours: int = 12  # 08:00–20:00
    cohort_seed: int = 9520

    # Live simulation clock ---------------------------------------------------------
    seed_on_startup: bool = True
    # Clinical build: no demo tools on the API (clock controls, traffic injection), no published password, and a
    # clock that runs at real speed. Patient flow is still the synthetic day until Stage 2 (real clock, real events).
    clinical_mode: bool = False
    sim_autostart: bool = True
    sim_speed: float = 10.0  # simulated seconds per real second
    sim_tick_seconds: float = 1.0
    sim_start_min: int = 13 * 60 + 30  # fast-forward the demo day to 13:30 on seed

    # Optimisation / AI ---------------------------------------------------------------
    optimizer_time_limit_s: float = 2.5
    optimizer_workers: int = 8
    optimizer_window: int = 24
    # Deterministic solving: same input → same plan under any CPU load, at the cost of single-threaded search.
    # Unset = on in the test environment (reproducible tests and scenario runs), off otherwise (wall-clock budget).
    optimizer_deterministic: bool | None = None
    planning_quantile: str = Field(default="p80", pattern="^(p50|p80|p90)$")
    # Synthetic generator shape: "empirical" = aggregate public-data profiles (app/simulation/profile_data),
    # "builtin" = the original hand-set assumptions.
    synthetic_profile: Literal["empirical", "builtin"] = "empirical"
    model_dir: str = "ml_models"

    # DICOM gateway: Modality Worklist (C-FIND) + MPPS (N-CREATE / N-SET) for CT scanners ----------------
    # Off by default. Runs inside ONE API process (it binds a TCP port). Bind to 127.0.0.1 unless scanners on the
    # network must reach it; then restrict callers with dicom_allowed_aets (required in production).
    dicom_enabled: bool = False
    dicom_host: str = "127.0.0.1"
    dicom_port: int = Field(default=11112, ge=1, le=65535)
    dicom_ae_title: str = Field(default="SMARTCT", min_length=1, max_length=16)
    dicom_allowed_aets: str = ""  # comma-separated calling AE titles; empty = any caller

    @property
    def session_cookie_name(self) -> str:
        """``__Host-`` binds the cookie to this exact host over HTTPS (no Domain, Path=/), so a sibling subdomain
        cannot plant or overwrite it; browsers accept the prefix only on Secure cookies."""
        return "__Host-smartct_session" if self.session_cookie_secure else "smartct_session"

    @model_validator(mode="after")
    def _secrets(self) -> "Settings":
        if self.optimizer_deterministic is None:
            self.optimizer_deterministic = self.environment == "test"
        if self.session_cookie_secure is None:
            self.session_cookie_secure = self.environment == "production"
        if not self.jwt_secret and self.jwt_secret_file:
            self.jwt_secret = _load_or_create_secret(Path(self.jwt_secret_file), create=self.environment != "production")
        if not self.jwt_secret:
            if self.environment == "production":
                raise ValueError("SMARTCT_JWT_SECRET must be set in production")
            # Development / test: ephemeral secret (tokens invalidate on restart).
            self.jwt_secret = secrets.token_urlsafe(48)
            if self.environment == "development":
                warnings.warn("SMARTCT_JWT_SECRET not set — using an ephemeral development secret", stacklevel=2)
        if len(self.jwt_secret) < 32:
            raise ValueError("SMARTCT_JWT_SECRET must be at least 32 characters")
        if self.environment == "production" and self.dicom_enabled and not self.dicom_allowed_aet_set:
            raise ValueError("SMARTCT_DICOM_ALLOWED_AETS must list the scanners' AE titles in production")
        if self.environment == "production" and self.demo_password == DEFAULT_DEMO_PASSWORD:
            raise ValueError("SMARTCT_DEMO_PASSWORD must be changed from the published default in production")
        if self.clinical_mode:
            if self.demo_password == DEFAULT_DEMO_PASSWORD:
                raise ValueError("SMARTCT_DEMO_PASSWORD must be changed from the published default in the clinical build")
            self.sim_speed, self.sim_autostart = 1.0, True
        return self

    @property
    def dicom_allowed_aet_set(self) -> set[str]:
        return {a.strip() for a in self.dicom_allowed_aets.split(",") if a.strip()}

    @property
    def operating_end_min(self) -> int:
        return self.operating_start_min + self.operating_hours * 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
