"""WebSocket hub delivery: ordered and lossless under bursts from worker threads, with and without Redis fan-out.

The Redis tests run only when SMARTCT_TEST_REDIS_URL points at a disposable Redis (e.g. a throwaway container).
"""

from __future__ import annotations

import asyncio
import os
import threading

import pytest

from app.websocket.hub import Connection, Hub

REDIS_URL = os.environ.get("SMARTCT_TEST_REDIS_URL")


class FakeWS:
    def __init__(self) -> None:
        self.got: list[dict] = []

    async def send_json(self, msg: dict) -> None:
        await asyncio.sleep(0)  # yield, as a real socket would
        self.got.append(msg)


async def _burst(hub: Hub, n: int, threads: int = 4) -> list[FakeWS]:
    sockets = [FakeWS(), FakeWS()]
    for ws in sockets:
        hub.add(Connection(ws=ws, user_id=1, role="radtech", audiences={"staff"}))

    def worker(k: int) -> None:
        for i in range(n):
            hub.publish({"type": "event", "data": {"thread": k, "seq": i}})

    ts = [threading.Thread(target=worker, args=(k,)) for k in range(threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    for _ in range(600):
        if all(len(ws.got) >= n * threads for ws in sockets):
            break
        await asyncio.sleep(0.05)
    return sockets


def _assert_complete_and_ordered(sockets: list[FakeWS], n: int, threads: int = 4) -> None:
    for ws in sockets:
        assert len(ws.got) == n * threads
        for k in range(threads):
            seqs = [m["data"]["seq"] for m in ws.got if m["data"]["thread"] == k]
            assert seqs == list(range(n)), "per-publisher order must be preserved"


def test_in_process_burst_is_ordered_and_lossless():
    async def run() -> None:
        hub = Hub()
        await hub.start(None)
        try:
            sockets = await _burst(hub, 500)
            _assert_complete_and_ordered(sockets, 500)
        finally:
            await hub.stop()

    asyncio.run(run())


@pytest.mark.skipif(not REDIS_URL, reason="set SMARTCT_TEST_REDIS_URL to a disposable Redis")
def test_redis_burst_is_ordered_and_lossless():
    async def run() -> None:
        hub = Hub()
        await hub.start(REDIS_URL)
        try:
            assert hub.redis_live
            sockets = await _burst(hub, 1500)  # 6000 messages: far beyond the connection pool
            _assert_complete_and_ordered(sockets, 1500)
            assert hub.redis_errors == 0
        finally:
            await hub.stop()

    asyncio.run(run())


@pytest.mark.skipif(not REDIS_URL, reason="set SMARTCT_TEST_REDIS_URL to a disposable Redis")
def test_redis_publish_failure_falls_back_to_local_delivery():
    async def run() -> None:
        hub = Hub()
        await hub.start(REDIS_URL)
        try:
            def broken_pipeline(*_a, **_k):
                raise ConnectionError("simulated Redis outage")

            hub.redis.pipeline = broken_pipeline  # type: ignore[method-assign]
            sockets = await _burst(hub, 50, threads=2)
            _assert_complete_and_ordered(sockets, 50, threads=2)
            assert hub.redis_errors >= 1
        finally:
            await hub.stop()

    asyncio.run(run())
