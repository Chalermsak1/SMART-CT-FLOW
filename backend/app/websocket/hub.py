"""WebSocket fan-out hub.

* Thread-safe ``publish`` (engine and request handlers run in worker threads).
* Messages are only published after the DB transaction commits (see ``services.events``).
* Optional Redis pub/sub fan-out for multi-process deployments; falls back to
  in-process delivery when Redis is not configured or unreachable.
* With Redis, each process also publishes its client count (a key that expires), so the process running the
  simulation engine knows when clients connected to *other* processes need live snapshots.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket

log = logging.getLogger("smartct.ws")
CHANNEL = "smartct:operations"
PRESENCE_PREFIX = "smartct:ws:clients:"


@dataclass(eq=False)
class Connection:
    ws: WebSocket
    user_id: int | None
    role: str | None
    audiences: set[str]
    topics: set[str] = field(default_factory=lambda: {"*"})
    referring_hospital_id: int | None = None

    def accepts(self, msg: dict) -> bool:
        aud = msg.get("audience")
        if aud is not None and aud not in self.audiences:
            return False
        topic = msg.get("type", "")
        if self.referring_hospital_id is not None:
            if topic == "snapshot":
                pass
            elif topic == "event":
                data = msg.get("data") or {}
                if data.get("category") != "transfer" or (data.get("payload") or {}).get("referring_hospital_id") != self.referring_hospital_id:
                    return False
            elif topic == "notification":
                data = msg.get("data") or {}
                if (data.get("payload") or {}).get("referring_hospital_id") != self.referring_hospital_id:
                    return False
            elif topic.startswith("transfer."):
                data = msg.get("data") or {}
                if data.get("referring_hospital_id") != self.referring_hospital_id:
                    return False
            else:
                return False
        return "*" in self.topics or topic in self.topics or topic.split(".")[0] in self.topics


class Hub:
    """Single ordered dispatcher: messages are queued from any thread and delivered in publish order by one task
    (batched Redis PUBLISH when fan-out is configured, otherwise direct broadcast). If Redis fails or its
    subscriber is down, messages are delivered in-process instead of being dropped, and the subscriber reconnects
    with back-off."""

    def __init__(self, presence_every: float = 2.0, presence_ttl: float = 10.0) -> None:
        self.instance_id = uuid.uuid4().hex[:12]
        self.presence_every = presence_every
        self.presence_ttl = presence_ttl
        self.remote_clients = 0  # clients connected to other processes (via Redis presence keys)
        self.remote_audiences: dict[str, int] = {}
        self._presence_task: asyncio.Task | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.connections: set[Connection] = set()
        self._lock = threading.Lock()
        self.recent: deque[dict] = deque(maxlen=500)
        self.redis = None
        self._redis_task: asyncio.Task | None = None
        self._pump_task: asyncio.Task | None = None
        self._queue: asyncio.Queue | None = None
        self._subscribed = asyncio.Event()
        self.sent = 0
        self.redis_errors = 0

    # lifecycle -----------------------------------------------------------------------------
    async def start(self, redis_url: str | None) -> None:
        self.loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        self._subscribed = asyncio.Event()
        if redis_url:
            try:
                import redis.asyncio as aioredis

                client = aioredis.from_url(redis_url, decode_responses=True, health_check_interval=30)
                await asyncio.wait_for(client.ping(), timeout=2)
                self.redis = client
                self._redis_task = asyncio.create_task(self._redis_listener())
                self._presence_task = asyncio.create_task(self._presence())
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._subscribed.wait(), timeout=2)
                log.info("WebSocket fan-out via Redis %s", redis_url)
            except Exception as exc:  # noqa: BLE001 - optional dependency, fall back
                log.warning("Redis unavailable (%s); using in-process WebSocket fan-out", exc)
                self.redis = None
        self._pump_task = asyncio.create_task(self._pump())

    async def stop(self) -> None:
        for task in (self._pump_task, self._redis_task, self._presence_task):
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        self._pump_task = self._redis_task = self._presence_task = None
        self.remote_clients, self.remote_audiences = 0, {}
        if self.redis is not None:
            with contextlib.suppress(Exception):
                await self.redis.delete(PRESENCE_PREFIX + self.instance_id)  # withdraw our clients at once
            with contextlib.suppress(Exception):
                await self.redis.aclose()
            self.redis = None
        self.loop = None
        self._queue = None

    @property
    def redis_live(self) -> bool:
        return self.redis is not None and self._subscribed.is_set()

    async def _redis_listener(self) -> None:
        delay = 0.5
        while True:
            pubsub = self.redis.pubsub()
            try:
                await pubsub.subscribe(CHANNEL)
                self._subscribed.set()
                delay = 0.5
                async for item in pubsub.listen():
                    if item.get("type") == "message":
                        try:
                            msg = json.loads(item["data"])
                        except ValueError:
                            continue
                        await self._broadcast(msg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - reconnect with back-off, fall back meanwhile
                self.redis_errors += 1
                log.warning("Redis subscriber lost (%s); in-process delivery until it reconnects", exc)
            finally:
                self._subscribed.clear()
                with contextlib.suppress(Exception):
                    await pubsub.aclose()
            await asyncio.sleep(delay)
            delay = min(15.0, delay * 2)

    async def _presence(self) -> None:
        """Publish this process's client and per-audience counts and total the other processes' (the keys expire
        if a process dies)."""
        own = PRESENCE_PREFIX + self.instance_id
        while True:
            try:
                with self._lock:
                    mine: dict[str, int] = {"_total": len(self.connections)}
                    for c in self.connections:
                        for a in c.audiences:
                            mine[a] = mine.get(a, 0) + 1
                await self.redis.set(own, json.dumps(mine), px=int(self.presence_ttl * 1000))
                keys = [k async for k in self.redis.scan_iter(match=PRESENCE_PREFIX + "*", count=100) if k != own]
                total, audiences = 0, {}
                for raw in (await self.redis.mget(keys) if keys else []):
                    try:
                        other = json.loads(raw) if raw else {}
                    except ValueError:
                        continue
                    total += int(other.get("_total", 0))
                    for a, n in other.items():
                        if a != "_total":
                            audiences[a] = audiences.get(a, 0) + int(n)
                self.remote_clients, self.remote_audiences = total, audiences
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - without Redis no other process can reach its clients anyway
                self.remote_clients, self.remote_audiences = 0, {}
                log.debug("presence update failed: %s", exc)
            await asyncio.sleep(self.presence_every)

    async def _pump(self) -> None:
        assert self._queue is not None
        while True:
            batch = [await self._queue.get()]
            while len(batch) < 256 and not self._queue.empty():
                batch.append(self._queue.get_nowait())
            if self.redis_live:
                try:
                    async with self.redis.pipeline(transaction=False) as pipe:
                        for msg in batch:
                            pipe.publish(CHANNEL, json.dumps(msg, default=str))
                        await asyncio.wait_for(pipe.execute(), timeout=3)
                    continue
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - deliver locally rather than lose the batch
                    self.redis_errors += 1
                    log.warning("Redis publish failed (%s); delivered %d message(s) in-process", exc, len(batch))
            for msg in batch:
                with contextlib.suppress(Exception):
                    await self._broadcast(msg)

    # connections ---------------------------------------------------------------------------
    def add(self, conn: Connection) -> None:
        with self._lock:
            self.connections.add(conn)

    def remove(self, conn: Connection) -> None:
        with self._lock:
            self.connections.discard(conn)

    def audience_count(self, audience: str) -> int:
        """Connected clients of this audience in this process and (via Redis) in the others."""
        with self._lock:
            local = sum(1 for c in self.connections if audience in c.audiences)
        return local + (self.remote_audiences.get(audience, 0) if self.redis_live else 0)

    @property
    def connection_count(self) -> int:
        with self._lock:
            return len(self.connections)

    @property
    def has_listeners(self) -> bool:
        """Any WebSocket client in this process or (via Redis) in another one."""
        return self.connection_count > 0 or (self.redis_live and self.remote_clients > 0)

    # publishing ----------------------------------------------------------------------------
    def publish(self, msg: dict[str, Any]) -> None:
        """Thread-safe; never blocks the caller. Delivery order equals publish order."""
        self.recent.append(msg)
        loop, queue = self.loop, self._queue
        if loop is None or queue is None or loop.is_closed():
            return
        with contextlib.suppress(RuntimeError):  # loop shutting down
            loop.call_soon_threadsafe(queue.put_nowait, msg)

    async def _broadcast(self, msg: dict) -> None:
        with self._lock:
            targets = [c for c in self.connections if c.accepts(msg)]
        if not targets:
            return
        scoped_cache: dict[int, dict] = {}

        async def send(c: Connection) -> Connection | None:
            payload = msg
            if c.referring_hospital_id is not None and msg.get("type") == "snapshot":
                if c.referring_hospital_id not in scoped_cache:
                    from app.services.queue import scope_snapshot_for_referring

                    scoped_cache[c.referring_hospital_id] = {
                        "type": "snapshot",
                        "data": scope_snapshot_for_referring(msg["data"], c.referring_hospital_id),
                    }
                payload = scoped_cache[c.referring_hospital_id]
            try:
                await asyncio.wait_for(c.ws.send_json(payload), timeout=3)
                return None
            except Exception:  # noqa: BLE001 - client went away or too slow
                return c

        results = await asyncio.gather(*(send(c) for c in targets))
        dead = [c for c in results if c is not None]
        self.sent += len(targets) - len(dead)
        for c in dead:
            self.remove(c)


hub = Hub()
