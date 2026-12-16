"""Live KPIs and process mining over the operational database."""

from __future__ import annotations

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.timeutil import clock
from app.models import CTMachine, EmergencyCase, ExaminationOrder
from app.services import department as D
from app.services.clock import SimNow

STAGES = [
    {"id": "pre_scan_check", "label": "Pre-scan check / eGFR lab", "target": 10.0},
    {"id": "prep_bay", "label": "Prep bay (gown, IV)", "target": 12.0},
    {"id": "positioning", "label": "Room-in & positioning", "target": 5.0},
    {"id": "scan", "label": "Scan", "target": 7.0},
    {"id": "turnover", "label": "Turnover", "target": 5.0},
]
CHECK_KINDS = ("check_in", "screening", "lab_egfr", "handover", "ed_transport")
PREP_KINDS = ("gown", "iv_cannulation")


def load_day(db: Session, now: SimNow) -> list[ExaminationOrder]:
    return list(db.scalars(select(ExaminationOrder).where(ExaminationOrder.service_day == now.day)
                           .options(selectinload(ExaminationOrder.patient),
                                    selectinload(ExaminationOrder.prep_tasks))).all())


def stage_durations(e: ExaminationOrder, now: SimNow) -> dict[str, float]:
    m = now.minutes
    out: dict[str, float] = {}
    arrived = m(e.arrived_at)
    checks = [t for t in e.prep_tasks if t.kind in CHECK_KINDS and t.completed_at]
    preps = [t for t in e.prep_tasks if t.kind in PREP_KINDS and t.completed_at and t.started_at]
    if arrived is not None and checks:
        out["pre_scan_check"] = max(0.0, max(m(t.completed_at) for t in checks) - arrived)
    if preps:
        out["prep_bay"] = max(0.0, max(m(t.completed_at) for t in preps) - min(m(t.started_at) for t in preps))
    if e.room_in_at and e.scan_start_at:
        out["positioning"] = m(e.scan_start_at) - m(e.room_in_at)
    if e.scan_start_at and e.scan_end_at:
        out["scan"] = m(e.scan_end_at) - m(e.scan_start_at)
    if e.scan_end_at and e.room_out_at:
        out["turnover"] = m(e.room_out_at) - m(e.scan_end_at)
    return out


def process_mining(exams: list[ExaminationOrder], now: SimNow, *, window_min: float | None = None,
                   category: str | None = None) -> dict:
    rows: dict[str, list[float]] = {s["id"]: [] for s in STAGES}
    n = 0
    for e in exams:
        if category and e.category != category:
            continue
        if window_min is not None and e.room_out_at is not None and now.minutes(e.room_out_at) < now.minute - window_min:
            continue
        d = stage_durations(e, now)
        if d:
            n += 1
        for k, v in d.items():
            rows[k].append(v)
    stages, bottleneck = score_stages(rows, STAGES)
    return {"patients": n, "stages": stages, "bottleneck": bottleneck, "window_min": window_min, "category": category}


def score_stages(rows: dict[str, list[float]], stages: list[dict]) -> tuple[list[dict], str | None]:
    """Duration statistics per stage against its target; the worst stage over target is the bottleneck.
    Score = max(mean / target, 0.75 · P90 / target). Shared by live process mining and imported event logs."""
    out = []
    for s in stages:
        vals = np.array(rows[s["id"]]) if rows.get(s["id"]) else None
        if vals is None:
            out.append({**s, "n": 0, "mean": None, "p50": None, "p90": None, "score": 0.0, "bottleneck": False})
            continue
        mean, p90 = float(vals.mean()), float(np.percentile(vals, 90))
        score = max(mean / s["target"], 0.75 * p90 / s["target"])
        out.append({**s, "n": int(len(vals)), "mean": round(mean, 2), "p50": round(float(np.median(vals)), 2),
                    "p90": round(p90, 2), "score": round(score, 3), "bottleneck": False})
    scored = [s for s in out if s["n"] > 0]
    top = max(scored, key=lambda s: s["score"]) if scored else None
    if top and top["score"] > 1.0:
        top["bottleneck"] = True
    return out, (top["id"] if top and top["bottleneck"] else None)


def wait_minutes(e: ExaminationOrder, now: SimNow) -> float | None:
    """Idle waiting = (room-in or now) - arrival - active preparation time."""
    if e.arrived_at is None or e.is_emergency:
        return None
    end = now.minutes(e.room_in_at) if e.room_in_at else now.minute
    return max(0.0, end - now.minutes(e.arrived_at) - (e.active_prep_min or 0.0))


def kpis(db: Session, now: SimNow, exams: list[ExaminationOrder] | None = None) -> dict:
    exams = exams if exams is not None else load_day(db, now)
    t = now.minute
    routine = [e for e in exams if not e.is_emergency and e.status not in ("cancelled", "requested")]
    completed = [e for e in routine if e.status == "completed"]
    waits = [w for w in (wait_minutes(e, now) for e in routine) if w is not None]
    em_cases = list(db.scalars(select(EmergencyCase).join(ExaminationOrder, ExaminationOrder.id == EmergencyCase.exam_id)
                               .where(ExaminationOrder.service_day == now.day)).all())
    doors = [c.actual_door_to_ct for c in em_cases if c.actual_door_to_ct is not None]
    hours_row = D.get(db)
    opening = hours_row.opening_min  # the department's opening hour (settings)
    span = max(1e-6, t - opening)
    util = {}
    for m in db.scalars(select(CTMachine.id).order_by(CTMachine.id)).all():
        busy = 0.0
        for e in exams:
            if e.assigned_machine_id != m or e.room_in_at is None:
                continue
            a = max(opening, now.minutes(e.room_in_at))
            b = min(t, now.minutes(e.room_out_at)) if e.room_out_at else t
            busy += max(0.0, b - a)
        util[m] = round(min(1.0, busy / span), 4) if t > opening else 0.0
    pm = process_mining(exams, now, window_min=120.0)
    hours = max(1e-6, span / 60)
    targets = emergency_targets(db, em_cases)
    return {
        "total_scheduled": len(routine),
        "completed": len(completed),
        "remaining": len(routine) - len(completed),
        "in_progress": sum(1 for e in exams if e.status in ("in_room", "scanning", "turnover")),
        "emergencies_total": sum(1 for c in em_cases if c.status != "cancelled"),
        "emergencies_completed": sum(1 for c in em_cases if c.status == "completed"),
        "emergencies_pending_approval": sum(1 for c in em_cases if c.status in ("received", "proposed", "rejected")),
        "avg_wait_min": round(float(np.mean(waits)), 2) if waits else 0.0,
        "p90_wait_min": round(float(np.percentile(waits, 90)), 2) if waits else 0.0,
        "avg_door_to_ct_min": round(float(np.mean(doors)), 2) if doors else None,
        "utilization": util,
        "throughput_per_hour": round(sum(1 for e in exams if e.status == "completed") / hours, 2) if t > opening else 0.0,
        "operating": {"opening": clock(opening), "closing": clock(hours_row.closing_min)},
        "bottleneck": next(({"stage": s["id"], "label": s["label"], "mean": s["mean"], "p90": s["p90"], "target": s["target"],
                             "score": s["score"]} for s in pm["stages"] if s["bottleneck"]), None),
        "targets": targets,
    }


def emergency_targets(db: Session, em_cases: list[EmergencyCase]) -> dict:
    """Today's emergencies against the department's targets (door-to-CT, CT within the service window) and how many
    were announced before arrival. Stood-down pre-alerts are not counted."""
    st = D.get(db)
    cases = [c for c in em_cases if c.status != "cancelled"]
    scanned = sorted(c.actual_door_to_ct for c in cases if c.actual_door_to_ct is not None)
    waiting = [c for c in cases if c.actual_door_to_ct is None and c.status in ("received", "proposed", "approved", "rejected")]
    return {
        "door_to_ct_target_min": st.door_to_ct_target_min, "ct_within_target_min": st.ct_within_target_min,
        "total": len(cases), "scanned": len(scanned),
        "door_to_ct_met": sum(1 for d in scanned if d <= st.door_to_ct_target_min),
        "ct_within_met": sum(1 for d in scanned if d <= st.ct_within_target_min),
        "median_door_to_ct_min": round(float(np.median(scanned)), 1) if scanned else None,
        "prealerted": sum(1 for c in cases if c.prealert_at is not None),
        "stood_down": len(em_cases) - len(cases),
        "at_risk": [{"code": c.code, "predicted_door_to_ct": c.predicted_door_to_ct} for c in waiting
                    if c.predicted_door_to_ct is not None and c.predicted_door_to_ct > st.door_to_ct_target_min],
    }
