"""WebSocket /ws/operations: authenticated, audience-filtered live operational updates."""

from __future__ import annotations

import asyncio
import contextlib
import json

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.config import get_settings
from app.core.permissions import audiences_for
from app.core.security import decode_token
from app.database.session import SessionLocal
from app.models import User
from app.services.clock import sim_now
from app.services.queue import snapshot
from app.websocket.hub import Connection, hub

router = APIRouter()


@router.websocket("/ws/operations")
async def operations(ws: WebSocket, token: str | None = None, topics: str | None = None) -> None:
    """Query params: ``token`` (JWT, required unless SMARTCT_WS_REQUIRE_AUTH=false), ``topics`` (comma list).

    Server -> client messages: ``hello``, ``snapshot``, ``event``, ``notification``, ``schedule.*``,
    ``emergency.*``, ``transfer.*``, ``machine.*``, ``pong``. Client -> server: ``{"type":"ping"}``,
    ``{"type":"subscribe","topics":[...]}``, ``{"type":"snapshot"}``.
    """
    user = None
    if token:
        try:
            payload = decode_token(token)
            with SessionLocal() as db:
                user = db.get(User, int(payload["sub"]))
                if user is not None and not user.is_active:
                    user = None
                if user is not None:
                    db.expunge(user)
        except (jwt.PyJWTError, KeyError, ValueError):
            user = None
    if user is None and get_settings().ws_require_auth:
        await ws.close(code=4401, reason="authentication required")
        return
    await ws.accept()
    conn = Connection(ws=ws, user_id=user.id if user else None, role=user.role if user else None,
                      audiences=audiences_for(user.role) if user else {"public"},
                      topics=set(topics.split(",")) if topics else {"*"})
    hub.add(conn)
    try:
        await ws.send_json({"type": "hello", "data": {"user": user.username if user else None,
                                                      "role": user.role if user else None,
                                                      "audiences": sorted(conn.audiences)}})
        await _send_snapshot(ws)
        while True:
            raw = await ws.receive_text()
            with contextlib.suppress(ValueError, TypeError):
                msg = json.loads(raw)
                kind = msg.get("type")
                if kind == "ping":
                    await ws.send_json({"type": "pong"})
                elif kind == "subscribe" and isinstance(msg.get("topics"), list):
                    conn.topics = {str(t) for t in msg["topics"]} or {"*"}
                    await ws.send_json({"type": "subscribed", "data": sorted(conn.topics)})
                elif kind == "snapshot":
                    await _send_snapshot(ws)
    except WebSocketDisconnect:
        pass
    finally:
        hub.remove(conn)


async def _send_snapshot(ws: WebSocket) -> None:
    def build() -> dict:
        with SessionLocal() as db:
            return snapshot(db, sim_now(db), project=False, clinical=False)

    data = await asyncio.to_thread(build)
    await ws.send_text(json.dumps({"type": "snapshot", "data": data}, default=str))
