"""Import of process-mining event logs (IEEE XES, or CSV) and stage mining over them.

This is the path a hospital's RIS/HIS export would take into the bottleneck analysis: a log of (case,
activity, timestamp) rows plus a mapping of stages to start/end activities and target minutes. It is tested on
a real, anonymised hospital log (4TU "Sepsis Cases", see scripts/mine_event_log.py). Logs are analysed in
memory and never stored.
"""

from __future__ import annotations

import csv
import gzip
import io
import statistics
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.services.analytics import score_stages


@dataclass(frozen=True)
class Event:
    case_id: str
    activity: str
    time: datetime
    resource: str | None = None
    lifecycle: str | None = None


@dataclass
class EventLog:
    events: list[Event]
    cases: int
    skipped_no_time: int = 0
    source: str = ""
    by_case: dict[str, list[Event]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        grouped: dict[str, list[Event]] = defaultdict(list)
        for e in self.events:
            grouped[e.case_id].append(e)
        self.by_case = {c: sorted(evs, key=lambda e: e.time) for c, evs in grouped.items()}  # stable sort
        self.events = [e for evs in self.by_case.values() for e in evs]


@dataclass(frozen=True)
class StageSpec:
    id: str
    label: str
    start_activity: str
    end_activity: str
    target: float  # minutes


def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _parse_time(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def read_xes(src: bytes | str | Path) -> EventLog:
    """Parse an XES log (plain or gzipped). Only trace names and event concept:name / time:timestamp /
    lifecycle:transition / org:resource|org:group are read; other attributes are ignored."""
    if isinstance(src, (str, Path)):
        raw = Path(src).read_bytes()
        name = str(src)
    else:
        raw, name = src, "<bytes>"
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    events: list[Event] = []
    pending: list[dict] = []
    trace_name: str | None = None
    depth = 0  # depth inside <trace>
    cases = skipped = 0
    for kind, el in ET.iterparse(io.BytesIO(raw), events=("start", "end")):
        tag = _tag(el)
        if kind == "start":
            if tag == "trace":
                depth, trace_name, pending = 1, None, []
            elif depth:
                depth += 1
            continue
        if tag == "trace":
            cases += 1
            cid = trace_name or f"case-{cases}"
            for ev in pending:
                if ev.get("time") is None:
                    skipped += 1
                    continue
                events.append(Event(cid, ev.get("activity", "?"), ev["time"], ev.get("resource"), ev.get("lifecycle")))
            depth = 0
            el.clear()
        elif depth:
            depth -= 1
            if tag == "event":
                attrs: dict = {}
                for child in el:
                    key, value = child.get("key"), child.get("value", "")
                    if key == "concept:name":
                        attrs["activity"] = value
                    elif key == "time:timestamp" and _tag(child) == "date":
                        attrs["time"] = _parse_time(value)
                    elif key == "lifecycle:transition":
                        attrs["lifecycle"] = value
                    elif key in ("org:resource", "org:group") and "resource" not in attrs:
                        attrs["resource"] = value
                pending.append(attrs)
                el.clear()
            elif depth == 1 and tag == "string" and el.get("key") == "concept:name":
                trace_name = el.get("value")
    return EventLog(events, cases, skipped, name)


def read_csv(path: str | Path, *, case: str, activity: str, timestamp: str, resource: str | None = None) -> EventLog:
    """One row per event; ISO-8601 timestamps. Rows without a parseable time are counted as skipped."""
    events: list[Event] = []
    skipped = 0
    seen: set[str] = set()
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            cid = row[case]
            seen.add(cid)
            t = _parse_time(row.get(timestamp) or "")
            if t is None:
                skipped += 1
                continue
            events.append(Event(cid, row[activity], t, row.get(resource) if resource else None))
    return EventLog(events, len(seen), skipped, str(path))


def _minutes(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 60.0


def mine_stages(log: EventLog, stages: list[StageSpec]) -> dict:
    """For each case: minutes from the first start activity to the first end activity at or after it.
    Cases with the start but no end are counted as incomplete."""
    rows: dict[str, list[float]] = {s.id: [] for s in stages}
    incomplete = Counter()
    for evs in log.by_case.values():
        for s in stages:
            start = next((e.time for e in evs if e.activity == s.start_activity), None)
            if start is None:
                continue
            end = next((e.time for e in evs if e.activity == s.end_activity and e.time >= start), None)
            if end is None:
                incomplete[s.id] += 1
            else:
                rows[s.id].append(_minutes(start, end))
    specs = [{"id": s.id, "label": s.label, "start": s.start_activity, "end": s.end_activity, "target": s.target}
             for s in stages]
    scored, bottleneck = score_stages(rows, specs)
    for st in scored:
        st["incomplete"] = int(incomplete[st["id"]])
    return {"source": log.source, "cases": log.cases, "events": len(log.events), "skipped_no_time": log.skipped_no_time,
            "stages": scored, "bottleneck": bottleneck}


def discover(log: EventLog, top: int = 10) -> dict:
    """Activity counts, most frequent variants and directly-follows edges with median transition minutes."""
    activities = Counter(e.activity for e in log.events)
    variants = Counter(tuple(e.activity for e in evs) for evs in log.by_case.values())
    gaps: dict[tuple[str, str], list[float]] = defaultdict(list)
    for evs in log.by_case.values():
        for a, b in zip(evs, evs[1:]):
            gaps[(a.activity, b.activity)].append(_minutes(a.time, b.time))
    edges = sorted(({"from": a, "to": b, "count": len(v), "median_min": round(statistics.median(v), 2)}
                    for (a, b), v in gaps.items()), key=lambda e: -e["count"])
    return {"cases": log.cases, "events": len(log.events), "activities": dict(activities.most_common()),
            "variants": [{"count": c, "share": round(c / max(1, log.cases), 4), "path": list(v)}
                         for v, c in variants.most_common(top)],
            "directly_follows": edges[: top * 3]}
