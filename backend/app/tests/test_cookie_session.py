"""Browser sessions: HttpOnly cookie + per-session CSRF token; bearer tokens keep working for scripts."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import get_settings
from app.tests.conftest import PASSWORD, new_user

LOGIN = "/api/v1/auth/login"


@pytest.fixture()
def browser(engine):
    """A client of its own: the shared one must never carry a session cookie into other tests."""
    from app.main import app

    c = TestClient(app)
    yield c
    c.cookies.clear()


def _cookie_login(c: TestClient, user: str = "radtech"):
    r = c.post(LOGIN, json={"username": user, "password": PASSWORD, "session": "cookie"})
    assert r.status_code == 200, r.text
    return r


def test_cookie_login_keeps_the_token_out_of_reach_of_page_scripts(browser):
    r = _cookie_login(browser)
    body = r.json()
    assert "access_token" not in body and body["token_type"] == "cookie"
    assert body["user"]["username"] == "radtech" and len(body["csrf_token"]) >= 20
    set_cookie = r.headers["set-cookie"]
    name = get_settings().session_cookie_name
    assert set_cookie.startswith(f"{name}=")
    low = set_cookie.lower()
    assert "httponly" in low and "samesite=strict" in low and "path=/" in low
    assert "max-age" not in low and "expires" not in low  # ends with the browser session; the JWT expires anyway
    me = browser.get("/api/v1/auth/me")
    assert me.status_code == 200 and me.json()["username"] == "radtech"
    assert me.json()["csrf_token"] == body["csrf_token"]  # a reloaded page gets it back from the server


def test_changes_through_the_cookie_need_the_sessions_csrf_token(browser, day):
    csrf = _cookie_login(browser).json()["csrf_token"]
    assert browser.get("/api/v1/queue/snapshot").status_code == 200  # reading needs no token
    r = browser.post("/api/v1/notifications/read-all")
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    assert browser.post("/api/v1/notifications/read-all", headers={"X-CSRF-Token": "x" * 32}).status_code == 403
    other = TestClient(browser.app)  # another user's session token does not fit this session
    try:
        other_csrf = _cookie_login(other, "analyst").json()["csrf_token"]
    finally:
        other.cookies.clear()
    assert browser.post("/api/v1/notifications/read-all", headers={"X-CSRF-Token": other_csrf}).status_code == 403
    assert browser.post("/api/v1/notifications/read-all", headers={"X-CSRF-Token": csrf}).status_code == 200


def test_bearer_tokens_still_work_without_csrf_and_are_unchanged(client, engine, day):
    r = client.post(LOGIN, json={"username": "radtech", "password": PASSWORD})
    assert r.status_code == 200 and r.json()["token_type"] == "bearer" and "set-cookie" not in r.headers
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.post("/api/v1/notifications/read-all", headers=h).status_code == 200
    assert "csrf_token" not in client.get("/api/v1/auth/me", headers=h).json()


def test_logout_clears_the_cookie(browser, api):
    # a throwaway user: signing out revokes every session of that user, the shared test tokens included
    name, pw = new_user(api)
    r = browser.post(LOGIN, json={"username": name, "password": pw, "session": "cookie"})
    assert r.status_code == 200, r.text
    r = browser.post("/api/v1/auth/logout")
    assert r.status_code == 204
    assert "max-age=0" in r.headers["set-cookie"].lower()
    assert browser.get("/api/v1/auth/me").status_code == 401
    assert browser.post("/api/v1/auth/logout").status_code == 204  # signing out twice is harmless


def test_production_cookie_is_secure_and_host_prefixed(monkeypatch):
    from app.core.config import Settings

    prod = {"environment": "production", "jwt_secret": "p" * 40, "demo_password": "not-the-published-one"}
    s = Settings(**prod)
    assert s.session_cookie_secure is True and s.session_cookie_name == "__Host-smartct_session"
    d = Settings(environment="development", jwt_secret="d" * 40)
    assert d.session_cookie_secure is False and d.session_cookie_name == "smartct_session"
    forced = Settings(**prod, session_cookie_secure=False)
    assert forced.session_cookie_name == "smartct_session"  # the __Host- prefix requires Secure


def test_websocket_takes_the_cookie_only_from_an_allowed_origin(browser, day):
    _cookie_login(browser)
    allowed = get_settings().cors_origins[0]
    with browser.websocket_connect("/ws/operations", headers={"origin": allowed}) as ws:
        ws.send_json({"type": "auth"})
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["data"]["user"] == "radtech"
    with browser.websocket_connect("/ws/operations", headers={"origin": "http://localhost:6666"}) as ws:
        ws.send_json({"type": "auth"})
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4401  # a page on another origin cannot ride on the session
    with browser.websocket_connect("/ws/operations", headers={"origin": "http://testserver"}) as ws:
        ws.send_json({"type": "auth"})  # same origin as the API (nginx in front keeps Host)
        assert ws.receive_json()["type"] == "hello"
