"""Multi-process load test: several API processes sharing one database and Redis.

Start two or more API processes against the same PostgreSQL + Redis (one of them holds the simulation lease),
then run, for example:

    python scripts/load_test.py --api http://localhost:18101 --api http://localhost:18102 \
        --clients 200 --http-concurrency 32 --duration 30

Phases
  1. Live fan-out — WebSocket clients spread round-robin over the processes, simulated clock running: every
     client must keep receiving live snapshots, whichever process it is connected to.
  2. Event latency — traffic reports sent alternately to each process; time until every client (same process
     or another one, via Redis) receives the resulting transfer.eta message.
  3. HTTP — concurrent GET /queue/snapshot and POST /ai/predict/duration spread over the processes.

Use a disposable database: the test starts the clock and reports traffic delays on a synthetic transfer.
Synthetic data only. Prints a summary and exits non-zero if a check fails.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field

import httpx
import websockets


@dataclass
class Client:
    idx: int
    api: str
    snapshots: list[float] = field(default_factory=list)  # arrival times (monotonic)
    minutes: list[float] = field(default_factory=list)
    eta_times: list[float] = field(default_factory=list)  # arrival times of transfer.eta messages
    error: str | None = None


def ws_url(api: str) -> str:
    return api.replace("http://", "ws://").replace("https://", "wss://") + "/ws/operations"


async def run_client(c: Client, token: str, stop: asyncio.Event, ready: asyncio.Event, n_ready: list[int], total: int) -> None:
    try:
        async with websockets.connect(ws_url(c.api), max_size=8 * 2**20, open_timeout=30) as ws:
            await ws.send(json.dumps({"type": "auth", "token": token}))
            while not stop.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                now = time.monotonic()
                msg = json.loads(raw)
                t = msg.get("type")
                if t == "hello":
                    n_ready[0] += 1
                    if n_ready[0] == total:
                        ready.set()
                elif t == "snapshot" and ready.is_set():
                    c.snapshots.append(now)
                    c.minutes.append(float(msg["data"]["clock"]["minute"]))
                elif t == "transfer.eta":
                    c.eta_times.append(now)
    except Exception as exc:  # noqa: BLE001 - reported in the summary
        c.error = f"{type(exc).__name__}: {exc}"
        if not ready.is_set():
            n_ready[0] += 1
            if n_ready[0] == total:
                ready.set()


def pct(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


async def http_load(apis: list[str], token: str, concurrency: int, duration: float) -> dict:
    lat: dict[str, list[float]] = defaultdict(list)
    errors: dict[str, int] = defaultdict(int)
    deadline = time.monotonic() + duration
    headers = {"authorization": f"Bearer {token}"}

    async def worker(i: int) -> None:
        api = apis[i % len(apis)]
        async with httpx.AsyncClient(base_url=api, headers=headers, timeout=30) as http:
            k = 0
            while time.monotonic() < deadline:
                name = "GET /queue/snapshot" if k % 3 else "POST /ai/predict/duration"
                t0 = time.monotonic()
                try:
                    r = (await http.get("/api/v1/queue/snapshot") if k % 3
                         else await http.post("/api/v1/ai/predict/duration", json={"protocol": "abdomen", "contrast": True}))
                    if r.status_code != 200:
                        errors[f"{name} {r.status_code}"] += 1
                    else:
                        lat[name].append((time.monotonic() - t0) * 1000)
                except httpx.HTTPError as exc:
                    errors[f"{name} {type(exc).__name__}"] += 1
                k += 1

    t0 = time.monotonic()
    await asyncio.gather(*(worker(i) for i in range(concurrency)))
    elapsed = time.monotonic() - t0
    return {"elapsed": elapsed, "lat": lat, "errors": dict(errors)}


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", action="append", required=True, help="API base URL (repeat for each process)")
    ap.add_argument("--ws-api", action="append", help="put the WebSocket clients only on these processes (default: all --api)")
    ap.add_argument("--clients", type=int, default=100)
    ap.add_argument("--http-concurrency", type=int, default=16)
    ap.add_argument("--duration", type=float, default=20.0, help="seconds per phase")
    ap.add_argument("--events", type=int, default=20)
    ap.add_argument("--user", default="radtech", help="starts the clock and runs the HTTP phase")
    ap.add_argument("--transfer-user", default="coordinator.b", help="reports traffic in phase 2 (transfers:write)")
    ap.add_argument("--password", default=os.environ.get("SMARTCT_DEMO_PASSWORD", "SmartCT-demo-2026"))
    args = ap.parse_args()
    apis = [a.rstrip("/") for a in args.api]
    ws_apis = [a.rstrip("/") for a in (args.ws_api or args.api)]
    failures: list[str] = []

    async with httpx.AsyncClient(timeout=30) as http:
        for a in apis:
            h = (await http.get(f"{a}/health")).json()
            eng = h.get("engine") or {}
            print(f"{a}: database={h.get('database')} redis={h.get('redis')} engine ticks={eng.get('ticks')} "
                  f"(only the process holding the simulation lease ticks)")
        r = await http.post(f"{apis[0]}/api/v1/auth/login", json={"username": args.user, "password": args.password})
        r.raise_for_status()
        token = r.json()["access_token"]
        auth = {"authorization": f"Bearer {token}"}
        r = await http.post(f"{apis[0]}/api/v1/auth/login", json={"username": args.transfer_user, "password": args.password})
        r.raise_for_status()
        coord = {"authorization": f"Bearer {r.json()['access_token']}"}
        await http.post(f"{apis[0]}/api/v1/simulation/start", headers=auth)

    # Phase 1 — live fan-out ------------------------------------------------------------------------------
    clients = [Client(i, ws_apis[i % len(ws_apis)]) for i in range(args.clients)]
    stop, ready, n_ready = asyncio.Event(), asyncio.Event(), [0]
    tasks = [asyncio.create_task(run_client(c, token, stop, ready, n_ready, len(clients))) for c in clients]
    t_connect = time.monotonic()
    await asyncio.wait_for(ready.wait(), timeout=120)
    connect_s = time.monotonic() - t_connect
    t1 = time.monotonic()
    await asyncio.sleep(args.duration)
    window = time.monotonic() - t1
    print(f"\nPhase 1 — live fan-out: {len(clients)} WebSocket clients over {len(ws_apis)} process(es) "
          f"(all authenticated in {connect_s:.1f}s), {window:.0f}s with the clock running")
    for a in ws_apis:
        cs = [c for c in clients if c.api == a]
        rates = [len(c.snapshots) / window for c in cs]
        gaps = [max(b - x for x, b in zip(c.snapshots, c.snapshots[1:])) if len(c.snapshots) > 1 else window for c in cs]
        starved = sum(1 for c in cs if len(c.snapshots) < 2)
        errs = sum(1 for c in cs if c.error)
        print(f"  {a}: {len(cs)} clients · snapshots/s median {statistics.median(rates):.2f} · "
              f"worst gap {max(gaps):.1f}s · clients with <2 snapshots: {starved} · errors: {errs}")
        if starved or errs:
            failures.append(f"live fan-out: {starved} starved / {errs} failed clients on {a}")

    # Phase 2 — event latency across processes ------------------------------------------------------------
    async with httpx.AsyncClient(timeout=30, headers=coord) as http:
        snap = (await http.get(f"{apis[0]}/api/v1/queue/snapshot")).json()
        departed = [t for t in snap.get("transfers", []) if t.get("status") == "departed"]
        lat_same: list[float] = []
        lat_other: list[float] = []
        missed = sent = conflicts = 0
        if not departed:
            print("\nPhase 2 — skipped: no transfer is en route in this scenario state")
        else:
            tr = departed[0]
            for k in range(args.events):
                target = apis[k % len(apis)]
                t0 = time.monotonic()
                # 4 min per report: above the 3-min ETA-change threshold, so every report emits transfer.eta
                for _attempt in range(5):  # a 409 is an optimistic-lock conflict with the engine tick: retry
                    r = await http.post(f"{target}/api/v1/transfers/{tr['id']}/traffic", json={"delay_min": 4})
                    if r.status_code != 409:
                        break
                    conflicts += 1
                    await asyncio.sleep(0.2)
                if r.status_code != 200:
                    failures.append(f"traffic report via {target}: {r.status_code} {r.text[:120]}")
                    break
                sent += 1
                await asyncio.sleep(2.0)
                for c in clients:
                    arr = [v for v in c.eta_times if t0 <= v < t0 + 2.0]
                    if not arr:
                        missed += 1
                        continue
                    (lat_same if c.api == target else lat_other).append((min(arr) - t0) * 1000)  # incl. retries
            print(f"\nPhase 2 — event latency: {sent} traffic reports alternating over the processes "
                  f"(request start → transfer.eta at each client)")
            for name, v in (("same process", lat_same), ("other process (via Redis)", lat_other)):
                if v:
                    print(f"  {name:26s} n={len(v):5d}  p50 {pct(v, .5):6.0f} ms  p95 {pct(v, .95):6.0f} ms  max {max(v):6.0f} ms")
            print(f"  deliveries missed: {missed} of {sent * len(clients)} · 409 conflicts retried: {conflicts}")
            if missed:
                failures.append(f"event fan-out: {missed} deliveries missed")
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)

    # Phase 3 — HTTP ---------------------------------------------------------------------------------------
    res = await http_load(apis, token, args.http_concurrency, args.duration)
    n = sum(len(v) for v in res["lat"].values())
    print(f"\nPhase 3 — HTTP: {args.http_concurrency} concurrent clients over {len(apis)} processes, "
          f"{res['elapsed']:.0f}s: {n} OK requests ({n / res['elapsed']:.0f}/s), errors {res['errors'] or 0}")
    for name, v in res["lat"].items():
        print(f"  {name:26s} n={len(v):6d}  p50 {pct(v, .5):6.0f} ms  p95 {pct(v, .95):6.0f} ms  p99 {pct(v, .99):6.0f} ms")
    if res["errors"]:
        failures.append(f"HTTP errors: {res['errors']}")

    print("\n" + ("FAILED: " + "; ".join(failures) if failures else "ALL CHECKS PASSED") + "\n(synthetic data; one machine — not a capacity guarantee)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
