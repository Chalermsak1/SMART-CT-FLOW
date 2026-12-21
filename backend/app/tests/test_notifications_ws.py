"""Notifications (dedup, retry, read state) and the authenticated WebSocket stream."""

from __future__ import annotations

import pytest
from starlette.websockets import WebSocketDisconnect

from app.core.timeutil import utcnow
from app.services.clock import sim_now
from app.services.notifications import dispatch_pending, notify


def test_dedup_and_update_in_place(day, db):
    now = sim_now(db)
    n1, c1 = notify(db, kind="t", audience="staff", title="A", body="one", dedup_key="k:1", sim_at=now.utc)
    n2, c2 = notify(db, kind="t", audience="staff", title="A", body="one", dedup_key="k:1", sim_at=now.utc)
    assert c1 and not c2 and n1.id == n2.id and n2.occurrences == 2
    n3, c3 = notify(db, kind="t", audience="staff", title="A", body="changed", dedup_key="k:1", sim_at=now.utc)
    assert not c3 and n3.body == "changed" and n3.read_at is None


def test_retry_with_backoff_then_undelivered_without_clients(day, db):
    now = sim_now(db)
    n, _ = notify(db, kind="t", audience="transfer", title="T", body="b", dedup_key="k:retry", sim_at=now.utc)
    n.max_attempts = 3
    for _ in range(3):
        n.next_attempt_at = utcnow()
        dispatch_pending(db)
    assert n.status == "undelivered" and n.attempts == 3 and "no connected" in n.last_error


def test_audience_filtering_and_read_state(day, api):
    coord = api("coordinator.b", "GET", "notifications?limit=200").json()
    assert set(coord["audiences"]) == {"transfer"}
    assert all(n["audience"] == "transfer" for n in coord["items"])
    staff = api("radtech", "GET", "notifications?limit=1").json()
    if staff["items"]:
        nid = staff["items"][0]["id"]
        assert api("radtech", "POST", f"notifications/{nid}/read").json()["read_at"] is not None
        assert api("coordinator.b", "POST", f"notifications/{nid}/read").status_code in (403, 200)
    r = api("nurse", "POST", "notifications/read-all").json()
    assert r["marked"] >= 0
    assert api("nurse", "GET", "notifications?unread=true").json()["unread"] == 0


def _close_code(ws) -> int:
    with pytest.raises(WebSocketDisconnect) as exc:
        for _ in range(5):
            ws.receive_json()
    return exc.value.code


def test_websocket_requires_auth_message_first(client, engine):
    with client.websocket_connect("/ws/operations") as ws:
        ws.send_json({"type": "ping"})  # anything but an auth message
        assert _close_code(ws) == 4401


def test_websocket_rejects_invalid_token(client, engine):
    with client.websocket_connect("/ws/operations") as ws:
        ws.send_json({"type": "auth", "token": "not-a-jwt"})
        assert _close_code(ws) == 4401


def test_websocket_refuses_token_in_url(client, engine, tokens):
    """Tokens in the URL end up in access logs (uvicorn, nginx, proxies): refuse them outright."""
    token = tokens["radtech"]["Authorization"].split()[1]
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/operations?token={token}") as ws:
            ws.receive_json()
    assert exc.value.code == 4400


def test_websocket_snapshot_and_live_events(day, client, tokens, api):
    token = tokens["radtech"]["Authorization"].split()[1]
    with client.websocket_connect("/ws/operations") as ws:
        ws.send_json({"type": "auth", "token": token})
        hello = ws.receive_json()
        assert hello["type"] == "hello" and "staff" in hello["data"]["audiences"]
        snap = ws.receive_json()
        assert snap["type"] == "snapshot" and len(snap["data"]["machines"]) == 2
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
        r = api("er.staff", "POST", "emergencies", json={"emergency_type": "pulmonary_embolism"})
        assert r.status_code == 201
        seen = set()
        for _ in range(40):
            msg = ws.receive_json()
            seen.add(msg["type"])
            if "emergency.proposed" in seen and "event" in seen:
                break
        assert {"emergency.proposed", "event"} <= seen, seen
        api("admin", "POST", "simulation/advance", json={"minutes": 1})  # dispatch delivers to connected staff
        for _ in range(60):
            msg = ws.receive_json()
            if msg["type"] == "notification":
                assert msg["data"]["audience"] in hello["data"]["audiences"]
                break
        else:
            pytest.fail("no notification delivered over WebSocket")


def test_cross_audience_duplicates_are_merged_and_reset_starts_clean(day, api, db):
    from sqlalchemy import select
    from app.models import TransferCase

    tr = db.scalars(select(TransferCase)).first()
    tr_id = tr.id if tr is not None else None
    now = sim_now(db)
    n1, _ = notify(db, kind="transfer.eta_changed", audience="transfer", severity="warning",
                   title="TR-099 arrival delayed by 12 min", body="Expected arrival 14:20.",
                   dedup_key="eta:dup-test:transfer", sim_at=now.utc, transfer_id=tr_id, payload={"shift_min": 12.0})
    n2, _ = notify(db, kind="transfer.eta_changed", audience="staff", severity="warning",
                   title="TR-099 arrival delayed by 12 min", body="Expected arrival 14:20.",
                   dedup_key="eta:dup-test:staff", sim_at=now.utc, transfer_id=tr_id, payload={"shift_min": 12.0})
    db.commit()
    res = api("radtech", "GET", "notifications?kind=transfer.eta_changed&limit=50").json()
    matches = [item for item in res["items"] if item["title"] == "TR-099 arrival delayed by 12 min"]
    assert len(matches) == 1 and matches[0]["occurrences"] == 2
    api("radtech", "POST", f"notifications/{matches[0]['id']}/read")
    after = api("radtech", "GET", "notifications?kind=transfer.eta_changed&unread=true&limit=50").json()
    assert not any(item["title"] == "TR-099 arrival delayed by 12 min" for item in after["items"])
    assert n1.id != n2.id  # two underlying audience rows, collapsed for multi-audience users

    # Freshly seeded delayed_transfer scenario does not start with 50+ unread notifications.
    from app.tests.conftest import seed

    seed("delayed_transfer")
    fresh = api("radtech", "GET", "notifications?limit=50").json()
    assert fresh["staff_unread"] < 15 and fresh["unread"] < 15
