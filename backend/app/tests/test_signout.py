"""Signing out ends the session on the server, not only in the browser, and the idle sign-out time is a bounded,
audited department setting that every signed-in user receives."""

from __future__ import annotations

import secrets

from app.tests.conftest import new_user as _new_user
from app.tests.conftest import seed




def test_logout_revokes_the_token_everywhere(client, api, engine):
    name, pw = _new_user(api)
    a = client.post("/api/v1/auth/login", json={"username": name, "password": pw}).json()["access_token"]
    b = client.post("/api/v1/auth/login", json={"username": name, "password": pw}).json()["access_token"]
    for tok in (a, b):
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    r = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {a}"})
    assert r.status_code == 204
    for tok in (a, b):
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    c = client.post("/api/v1/auth/login", json={"username": name, "password": pw}).json()["access_token"]
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {c}"}).status_code == 200


def test_cookie_logout_revokes_the_cookie_session(engine):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as admin_client:
        tok = admin_client.post("/api/v1/auth/login", json={"username": "admin", "password": _password()}).json()["access_token"]
        name, pw = secrets.token_hex(4), secrets.token_urlsafe(16)
        r = admin_client.post("/api/v1/users", headers={"Authorization": f"Bearer {tok}"},
                              json={"username": f"c.{name}", "full_name": "Cookie nurse (synthetic)", "role": "nurse", "password": pw})
        assert r.status_code == 201, r.text
    with TestClient(app) as browser:
        r = browser.post("/api/v1/auth/login", json={"username": f"c.{name}", "password": pw, "session": "cookie"})
        assert r.status_code == 200, r.text
        stolen = dict(browser.cookies)
        assert browser.get("/api/v1/auth/me").status_code == 200
        assert browser.post("/api/v1/auth/logout").status_code == 204
    with TestClient(app, cookies=stolen) as replay:  # the cookie copied before sign-out no longer works
        assert replay.get("/api/v1/auth/me").status_code == 401


def test_logout_is_audited(api, client, engine):
    name, pw = _new_user(api)
    res = client.post("/api/v1/auth/login", json={"username": name, "password": pw}).json()
    assert client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {res['access_token']}"}).status_code == 204
    rows = api("admin", "GET", "audit", params={"action": "auth.logout"}).json()["items"]
    assert any(r["entity_id"] == str(res["user"]["id"]) for r in rows), "logout must leave an audit row for this user"


def test_idle_signout_setting_is_bounded_audited_and_sent_to_every_user(api, engine):
    seed()
    before = api("radtech", "GET", "department/settings").json()
    assert before["idle_signout_min"] == 15
    r = api("radiologist", "PUT", "department/settings",
            json={"idle_signout_min": 3, "expected_version": before["row_version"]})
    assert r.status_code == 422, r.text
    r = api("radiologist", "PUT", "department/settings",
            json={"idle_signout_min": 30, "expected_version": before["row_version"]})
    assert r.status_code == 200, r.text
    assert r.json()["idle_signout_min"] == 30
    assert api("nurse", "GET", "auth/me").json()["idle_signout_min"] == 30
    rows = api("admin", "GET", "audit", params={"action": "department.settings"}).json()["items"]
    assert any("idle_signout_min" in str(x.get("detail")) for x in rows)
    after = api("radtech", "GET", "department/settings").json()
    api("radiologist", "PUT", "department/settings", json={"idle_signout_min": 15, "expected_version": after["row_version"]})


def _password() -> str:
    from app.tests.conftest import PASSWORD

    return PASSWORD
