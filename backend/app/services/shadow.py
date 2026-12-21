"""Shadow Mode: AI generates alternative schedules and replays them against the operational one.

Isolation guarantees:
* all operational reads happen in a dedicated session guarded by ``before_flush``:
  any attempt to add / modify / delete an entity raises ``ShadowIsolationError``;
* the read session is always rolled back, never committed;
* only a ``ShadowResult`` row is written, in a separate session, and that table has a
  CHECK constraint ``committed = false``.
"""

from __future__ import annotations

from sqlalchemy import event, select
from sqlalchemy.orm import Session, selectinload

from app.core import catalog as C
from app.core.config import get_settings
from app.models import ExaminationOrder, QueueEntry, ScanSession, ShadowResult, SimTruth, TransferCase, User
from app.scheduler.cpsat import Weights, optimize
from app.scheduler.heuristic import greedy_schedule
from app.scheduler.state import build_state
from app.scheduler.validate import validate_solution
from app.services.clock import SimNow, sim_now
from app.services.predictions import iv_in_room_required
from app.services.schedule import active_plan
from app.simulation import des as D
from app.simulation.synthetic import SynthExam, SynthPatient, SynthTransfer, Truth, truth_elapsed_to_km

STRATEGIES = {
    "balanced": Weights(),
    "throughput": Weights(idle=12, lane=5, wait=6),
    "patient_first": Weights(wait=20, max_wait=400, idle=2),
    "batching": Weights(changeover=25),
    "greedy": None,
}


class ShadowIsolationError(RuntimeError):
    pass


def guard_readonly(session: Session) -> None:
    @event.listens_for(session, "before_flush")
    def _block(sess, _ctx, _instances):  # noqa: ANN001
        if sess.new or sess.dirty or sess.deleted:
            raise ShadowIsolationError("Shadow Mode attempted to modify operational data")


def _truth(row: SimTruth) -> Truth:
    return Truth(row.positioning, row.setup, row.scan, row.turnover, row.iv_in_room, row.prep, row.arrival_lateness_min)


def _items_from_db(db: Session, now: SimNow, state) -> tuple[dict[int, D.DesItem], list[D.DesItem], dict, dict]:  # noqa: ANN001
    """Build replay items for unstarted exams from DB state + simulation truth (same inputs for both schedules)."""
    specs = state.specs
    truths = {t.exam_id: t for t in db.scalars(select(SimTruth)).all()}
    transfers = {tr.exam_id: tr for tr in db.scalars(select(TransferCase)).all()}
    items: dict[int, D.DesItem] = {}
    emergencies: list[D.DesItem] = []
    t = now.minute
    for j in state.jobs:
        ex = state.exams[j.exam_id]
        tr = truths.get(ex.id)
        if tr is None:
            continue
        truth = _truth(tr)
        occ, pre, p50, ppre = {}, {}, {}, {}
        for m in j.durations:
            o = truth.occupancy(specs[m], ex.protocol_code, iv_in_room=iv_in_room_required(ex, ex.patient))
            occ[m], pre[m] = o["total"], o["positioning"] + o["setup"]
            p50[m], ppre[m] = j.durations[m].p50, j.durations[m].pre_scan
        it = D.DesItem(key=ex.id, label=j.label, category=j.category, protocol=j.protocol, contrast=j.contrast,
                       priority=j.priority, mobility=j.mobility, isolation=j.isolation, weight_kg=j.weight_kg,
                       preferred=j.preferred_machine, allowed=list(j.durations), occupancy=occ, pre_scan=pre,
                       pred_p50=p50, pred_pre_scan=ppre, is_emergency=ex.is_emergency)
        pending_truth = sum((truth.prep.get(k.kind, k.est_min) if k.kind != "ed_transport" else k.est_min)
                            + (C.BAY_OVERHEAD_MIN if k.uses_bay else 0.0)
                            for k in ex.prep_tasks if k.status in ("pending", "in_progress"))
        if ex.is_emergency:
            it.door = j.door_at
            it.arrival = j.door_at or t
            emergencies.append(it)
            continue
        if ex.status == "ready":
            it.arrival, it.ready = now.minutes(ex.arrived_at) or t, t
        elif ex.status in ("arrived", "preparing"):
            it.arrival, it.ready = now.minutes(ex.arrived_at) or t, t + pending_truth
        elif ex.category == "TRANSFER" and ex.id in transfers:
            trc = transfers[ex.id]
            dep = now.minutes(trc.departed_at) or now.minutes(trc.planned_departure_at) or t
            arr = max(t, dep + truth_elapsed_to_km(trc.sim_profile, trc.distance_km, trc.distance_km))
            it.arrival, it.ready = arr, arr + pending_truth
        else:
            arr = (now.minutes(ex.expected_arrival_at) or t) + tr.arrival_lateness_min
            it.arrival = max(t, arr)
            it.ready = it.arrival + pending_truth
        it.active_prep = sum(truth.prep.get(k.kind, k.est_min) for k in ex.prep_tasks)
        items[ex.id] = it
    machine_free, last = {}, {}
    for m, ms in state.machines.items():
        sess = db.scalars(select(ScanSession).where(ScanSession.machine_id == m, ScanSession.status == "active")).first()
        if sess is not None and sess.exam_id in truths:
            ex = state.exams[sess.exam_id]
            o = _truth(truths[sess.exam_id]).occupancy(state.specs[m], ex.protocol_code, iv_in_room=False)
            machine_free[m] = max(t, now.minutes(sess.room_in_at) + o["total"])
        else:
            machine_free[m] = t
        if ms.down_windows:
            machine_free[m] = max(machine_free[m], max(b for _, b in ms.down_windows))
        last[m] = (ms.last_protocol, ms.last_contrast)
    return items, emergencies, machine_free, last


def _replay(items, emergencies, queues, machine_free, last, now: SimNow, specs) -> D.DesResult:  # noqa: ANN001
    """Replay both schedules on the department's live rooms (however many it has)."""
    delay = {m: s.transport_from_ed_min for m, s in specs.items()}
    res = D.run_des({k: v for k, v in items.items()}, queues, D.smart_policy(True), now=now.minute,
                    emergencies=emergencies, emergency_delay=delay, machine_free=machine_free, last=last, specs=specs)
    res.metrics = D.compute_metrics(res, specs=specs)
    return res


def run_live_shadow(*, strategy: str, user: User | None, read_db: Session, write_db: Session) -> ShadowResult:
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy}; choose from {sorted(STRATEGIES)}")
    guard_readonly(read_db)
    now = sim_now(read_db)
    state = build_state(read_db, now)
    s = get_settings()
    w = STRATEGIES[strategy]
    if w is None:
        sol = greedy_schedule(state.jobs, state.machines, now.minute)
    else:
        sol = optimize(state.jobs, state.machines, now.minute, weights=w, time_limit=s.optimizer_time_limit_s,
                       workers=s.optimizer_workers, window=s.optimizer_window, deterministic=s.optimizer_deterministic,
                       op_end=state.op_end)
    errors = validate_solution(state.jobs, state.machines, sol, now.minute)
    queue = read_db.scalars(select(QueueEntry).where(QueueEntry.status == "waiting")).all()
    op_queues: dict[str, list[int]] = {m: [] for m in state.machines}
    proj: dict[int, tuple[str, float | None]] = {}
    for q in sorted(queue, key=lambda q: q.position):
        op_queues.setdefault(q.machine_id, []).append(q.exam_id)
        proj[q.exam_id] = (q.machine_id, now.minutes(q.projected_start_at))
    sh_queues = {m: [p.exam_id for p in sol.machine_sequence(m)] for m in state.machines}
    items, ems, free, last = _items_from_db(read_db, now, state)
    for qs in (op_queues, sh_queues):
        for m in qs:
            qs[m] = [k for k in qs[m] if k in items]
    op = _replay(items, ems, op_queues, free, last, now, state.specs)
    sh = _replay(items, ems, sh_queues, free, last, now, state.specs)
    planned_sh = {p.exam_id: p.start for p in sol.placements}

    def adherence(res: D.DesResult, planned: dict[int, float | None]) -> float | None:
        errs = [abs(r.room_in - planned[r.key]) for r in res.records if planned.get(r.key) is not None]
        return round(sum(errs) / len(errs), 2) if errs else None

    moved = sum(1 for p in sol.placements if p.exam_id in proj and proj[p.exam_id][0] != p.machine_id)
    shifted = sum(1 for p in sol.placements if p.exam_id in proj and proj[p.exam_id][1] is not None
                  and abs(p.start - proj[p.exam_id][1]) >= 5)
    op_m = {**op.metrics, "schedule_prediction_error_min": adherence(op, {k: v[1] for k, v in proj.items()}),
            "schedule_disruption": {"moved_machine": 0, "shifted_5min": 0}}
    sh_m = {**sh.metrics, "schedule_prediction_error_min": adherence(sh, planned_sh),
            "schedule_disruption": {"moved_machine": moved, "shifted_5min": shifted}}
    keys = ["avg_wait_min", "p90_wait_min", "avg_door_to_ct_min", "idle_min", "avg_utilization",
            "throughput_per_hour", "overtime_min", "day_end_min", "schedule_prediction_error_min"]
    comparison = {k: {"operational": op_m.get(k), "shadow": sh_m.get(k),
                      "delta": round(sh_m[k] - op_m[k], 3) if isinstance(op_m.get(k), (int, float)) and isinstance(sh_m.get(k), (int, float)) else None}
                  for k in keys}
    comparison["schedule_disruption"] = sh_m["schedule_disruption"]
    plan = active_plan(read_db, now.day)
    row = ShadowResult(created_by=user.id if user else None, service_day=now.day, mode="live_snapshot", strategy=strategy,
                       base_plan_id=plan.id if plan else None, sim_at=now.utc,
                       config={"unstarted_exams": len(state.jobs), "machines": list(state.machines)},
                       operational_metrics=_strip(op_m), shadow_metrics=_strip(sh_m), comparison=comparison,
                       alternative_schedule=[{"exam_id": p.exam_id, "machine_id": p.machine_id, "sequence": p.sequence,
                                              "start": round(p.start, 2), "end": round(p.end, 2)} for p in sol.placements],
                       events_replayed=len(op.records) + len(sh.records),
                       solver={"status": sol.status, "solve_ms": sol.solve_ms, "validation_errors": errors[:5]},
                       committed=False)
    read_db.rollback()
    write_db.add(row)
    write_db.flush()
    return row


def run_day_replay(*, user: User | None, read_db: Session, write_db: Session, prep_bay: bool = True,
                   lane_splitting: bool = True, eta_sync: bool = True) -> ShadowResult:
    """Replay the full synthetic day (same cohort + ground truth) under traditional vs AI policies."""
    guard_readonly(read_db)
    now = sim_now(read_db)
    exams = read_db.scalars(select(ExaminationOrder).where(ExaminationOrder.service_day == now.day)
                            .options(selectinload(ExaminationOrder.patient), selectinload(ExaminationOrder.prep_tasks))).all()
    truths = {t.exam_id: t for t in read_db.scalars(select(SimTruth)).all()}
    trs = {tr.exam_id: tr for tr in read_db.scalars(select(TransferCase)).all()}
    from app.models import EmergencyCase

    cases = {c.exam_id: c for c in read_db.scalars(select(EmergencyCase)).all()}
    scheduled, ems = [], []
    for e in exams:
        if e.id not in truths or e.status in ("cancelled", "requested"):
            continue
        p = e.patient
        sp = SynthPatient(p.pseudo_id, p.category, p.mobility, p.isolation, p.age_band, p.sex, C.planning_weight(p.weight_kg), p.egfr,
                          p.egfr_recent, p.contrast_allergy, p.iv_in_situ, p.prior_room_min, p.clinical_note or "")
        se = SynthExam(e.id, sp, e.protocol_code, e.contrast, e.priority, _truth(truths[e.id]))
        if e.is_emergency and e.id in cases:
            se.emergency_type = cases[e.id].emergency_type
            se.door_at = now.minutes(cases[e.id].door_at)
            ems.append(se)
            continue
        if e.id in trs:
            tr = trs[e.id]
            se.transfer = SynthTransfer(tr.code, "?", now.minutes(tr.requested_at), now.minutes(tr.planned_departure_at),
                                        tr.route, tr.distance_km, {k: v for k, v in tr.sim_profile.items() if k != "_runtime"})
        scheduled.append(se)
    cfg = D.DesConfig(n_patients=len(scheduled), emergencies=len(ems), prep_bay=prep_bay, lane_splitting=lane_splitting,
                      eta_sync=eta_sync, seed=-1)
    day = D.Day(cfg, scheduled, ems)
    trad, smart = D.simulate_traditional(day), D.simulate_smart(day)
    keys = ["avg_wait_min", "p90_wait_min", "avg_door_to_ct_min", "idle_min", "avg_utilization", "throughput_per_hour",
            "overtime_min", "operating_hours", "transfer_arrival_to_ct_min"]
    comparison = {k: {"operational": trad.metrics.get(k), "shadow": smart.metrics.get(k)} for k in keys}
    row = ShadowResult(created_by=user.id if user else None, service_day=now.day, mode="day_replay",
                       strategy="traditional_vs_ai", sim_at=now.utc,
                       config={"prep_bay": prep_bay, "lane_splitting": lane_splitting, "eta_sync": eta_sync,
                               "patients": len(scheduled), "emergencies": len(ems), "fingerprint": day.fingerprint},
                       operational_metrics=_strip(trad.metrics), shadow_metrics=_strip(smart.metrics),
                       comparison=comparison, alternative_schedule=[],
                       events_replayed=len(trad.records) + len(smart.records), solver={}, committed=False)
    read_db.rollback()
    write_db.add(row)
    write_db.flush()
    return row


def _strip(m: dict) -> dict:
    return {k: v for k, v in m.items()}


def shadow_dict(r: ShadowResult) -> dict:
    from app.core.timeutil import to_local_iso

    return {"id": r.id, "created_at": to_local_iso(r.created_at), "mode": r.mode, "strategy": r.strategy,
            "service_day": r.service_day.isoformat(), "sim_at": to_local_iso(r.sim_at), "base_plan_id": r.base_plan_id,
            "config": r.config, "operational_metrics": r.operational_metrics, "shadow_metrics": r.shadow_metrics,
            "comparison": r.comparison, "events_replayed": r.events_replayed, "solver": r.solver,
            "committed": r.committed, "alternative_schedule_size": len(r.alternative_schedule)}
