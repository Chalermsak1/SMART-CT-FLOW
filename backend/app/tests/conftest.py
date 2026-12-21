"""Test fixtures: isolated SQLite database, seeded synthetic days, authenticated API client."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="smartct-tests-"))
os.environ.update({
    "SMARTCT_ENVIRONMENT": "test",
    # SMARTCT_TEST_DATABASE_URL runs the whole suite on another database, such as a disposable, empty PostgreSQL
    # (never one shared with SMARTCT_TEST_POSTGRES_URL: those tests drop its schema). The default is a new SQLite file.
    "SMARTCT_DATABASE_URL": os.environ.get("SMARTCT_TEST_DATABASE_URL") or f"sqlite:///{_TMP / 'test.db'}",
    "SMARTCT_SEED_ON_STARTUP": "false",
    "SMARTCT_SIM_AUTOSTART": "false",
    "SMARTCT_OPTIMIZER_TIME_LIMIT_S": "1.5",
    "SMARTCT_OPTIMIZER_WORKERS": "4",
    "SMARTCT_MODEL_DIR": str(_TMP / "models"),
    "SMARTCT_WS_REQUIRE_AUTH": "true",
})
os.environ.pop("SMARTCT_REDIS_URL", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.database.base import Base  # noqa: E402
from app.database.session import SessionLocal, configure_engine  # noqa: E402

PASSWORD = get_settings().demo_password
USERS = ["admin", "radiologist", "radtech", "nurse", "er.staff", "coordinator.a", "coordinator.b", "analyst"]


@pytest.fixture(scope="session")
def engine():
    eng = configure_engine(os.environ["SMARTCT_DATABASE_URL"])
    import app.models  # noqa: F401

    Base.metadata.create_all(eng)
    from app.simulation.scenarios import seed_reference

    with SessionLocal() as db:
        seed_reference(db)
        db.commit()
    return eng


@pytest.fixture()
def db(engine):
    s = SessionLocal()
    yield s
    s.rollback()
    s.close()


def seed(scenario: str = "normal", n: int = 95, start: float = 600.0, seed_: int | None = None) -> dict:
    from app.simulation.scenarios import reset_day

    with SessionLocal() as s:
        return reset_day(s, scenario=scenario, n_patients=n, start_minute=start, seed=seed_, running=False)


@pytest.fixture()
def day(engine) -> dict:
    """A fresh 95-patient synthetic day fast-forwarded to 10:00."""
    return seed()


@pytest.fixture(scope="session")
def client(engine):
    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def tokens(client) -> dict[str, dict]:
    out = {}
    for u in USERS:
        r = client.post("/api/v1/auth/login", json={"username": u, "password": PASSWORD})
        assert r.status_code == 200, r.text
        out[u] = {"Authorization": f"Bearer {r.json()['access_token']}"}
    return out


@pytest.fixture()
def api(client, tokens):
    def call(user: str, method: str, path: str, **kw):
        headers = {**tokens[user], **kw.pop("headers", {})}
        return client.request(method, path if path.startswith("/") else f"/api/v1/{path}", headers=headers, **kw)

    return call


@pytest.fixture()
def dicom_gateway(engine):
    """The DICOM gateway listening on a free local port, registered as the process-wide gateway."""
    import socket

    from app.integrations.dicom import server

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    gw = server.DicomGateway(ae_title="SMARTCT", host="127.0.0.1", port=port, allowed_calling_aets={"CT1", "CT2"})
    gw.start()
    server.gateway = gw
    yield gw
    gw.stop()
    server.gateway = None


def new_user(api, role: str = "nurse") -> tuple[str, str]:
    """A throwaway synthetic account. Signing out revokes every session of that user, so a test that signs out must
    never use the shared demo users: their session-wide tokens (the `tokens` fixture) would stop working."""
    import secrets

    name, pw = f"t.{secrets.token_hex(4)}", secrets.token_urlsafe(16)
    r = api("admin", "POST", "users", json={"username": name, "full_name": "Test user (synthetic)", "role": role,
                                             "password": pw})
    assert r.status_code == 201, r.text
    return name, pw
