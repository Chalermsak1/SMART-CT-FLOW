"""WebSocket /ws/operations: authenticated, audience-filtered live operational updates."""

from __future__ import annotations

import asyncio
import contextlib
import json
from urllib.parse import urlsplit

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import referring_hospital_id
from app.core.config import get_settings
from app.core.permissions import audiences_for
from app.core.security import decode_token
from app.database.session import SessionLocal
from app.models import User
from app.services.clock import sim_now
from app.services.queue import snapshot
from app.websocket.hub import Connection, hub

router = APIRouter()


AUTH_TIMEOUT_S = 5.0


def _user_from_token(token: object) -> User | None:
    if not isinstance(token, str) or not token:
        return None
    try:
        payload = decode_token(token)
        with SessionLocal() as db:
            user = db.scalars(
                select(User).where(User.id == int(payload["sub"])).options(selectinload(User.hospital))
            ).first()
            if user is None or not user.is_active or payload.get("tv", 0) != (user.token_version or 0):
                return None
            # Access hospital before expunging so referring_hospital_id works outside the session.
            _ = user.hospital
            db.expunge_all()
            return user
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def _cookie_origin_ok(ws: WebSocket) -> bool:
    """The session cookie is honoured only for a page of this application: the browser's Origin must be the
    API's own host (nginx in front keeps Host) or one of the configured UI origins. Otherwise any page could open
    a socket that rides on the cookie (cross-site WebSocket hijacking)."""
    origin = ws.headers.get("origin")
    if not origin:
        return False
    return origin in get_settings().cors_origins or urlsplit(origin).netloc == ws.headers.get("host")


@router.websocket("/ws/operations")
async def operations(ws: WebSocket, topics: str | None = None) -> None:
    """Authenticate with the FIRST message: ``{"type":"auth","token":"<JWT>"}`` (within 5 s), or, from the browser
    UI, ``{"type":"auth"}`` with the HttpOnly session cookie (accepted only from an allowed Origin).

    Tokens are never accepted in the URL (``?token=`` is refused with close code 4400) because URLs are written
    to access logs. Missing/invalid authentication closes with 4401 (unless SMARTCT_WS_REQUIRE_AUTH=false, which
    allows anonymous public updates). Query param ``topics`` (comma list) is optional.

    Server -> client messages: ``hello``, ``snapshot``, ``event``, ``notification``, ``schedule.*``,
    ``emergency.*``, ``transfer.*``, ``machine.*``, ``pong``. Client -> server: ``{"type":"auth"}`` (first),
    ``{"type":"ping"}``, ``{"type":"subscribe","topics":[...]}``, ``{"type":"snapshot"}``.
    """
    if "token" in ws.query_params:
        await ws.close(code=4400, reason="send the token in the first message, never in the URL")
        return
    await ws.accept()
    user = None
    try:
        first = json.loads(await asyncio.wait_for(ws.receive_text(), timeout=AUTH_TIMEOUT_S))
        if isinstance(first, dict) and first.get("type") == "auth":
            if first.get("token"):
                user = _user_from_token(first.get("token"))
            elif _cookie_origin_ok(ws):
                user = _user_from_token(ws.cookies.get(get_settings().session_cookie_name))
    except (asyncio.TimeoutError, ValueError, TypeError):
        user = None
    except WebSocketDisconnect:
        return
    if user is None and get_settings().ws_require_auth:
        await ws.close(code=4401, reason="authentication required")
        return
    ref_hosp_id = referring_hospital_id(user) if user else None
    conn = Connection(ws=ws, user_id=user.id if user else None, role=user.role if user else None,
                      audiences=audiences_for(user.role) if user else {"public"},
                      topics=set(topics.split(",")) if topics else {"*"},
                      referring_hospital_id=ref_hosp_id)
    hub.add(conn)
    try:
        await ws.send_json({"type": "hello", "data": {"user": user.username if user else None,
                                                      "role": user.role if user else None,
                                                      "audiences": sorted(conn.audiences)}})
        await _send_snapshot(ws, ref_hosp_id)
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
                    await _send_snapshot(ws, ref_hosp_id)
    except WebSocketDisconnect:
        pass
    finally:
        hub.remove(conn)


async def _send_snapshot(ws: WebSocket, ref_hosp_id: int | None = None) -> None:
    def build() -> dict:
        with SessionLocal() as db:
            return snapshot(db, sim_now(db), project=False, clinical=False, referring_hospital_id=ref_hosp_id)

    data = await asyncio.to_thread(build)
    await ws.send_text(json.dumps({"type": "snapshot", "data": data}, default=str))
