"""Two-machine CT schedule optimisation with Google OR-Tools CP-SAT.

Model (time unit = 0.1 min):

* one start variable per exam and one optional interval per compatible machine;
* exactly one machine per exam; machine compatibility is hard (protocol,
  contrast, ICU equipment, table weight limit);
* per-machine NoOverlap plus a circuit (AddCircuit) that orders exams and
  enforces sequence-dependent changeover (injector priming, body-region change);
* exams may not start before the machine is free: active scans are not part of
  the model at all; they only push the machine's availability. **An active scan
  is never interrupted**;
* releases: predicted readiness (prep complete / ambulance CT-ready / ED door + transport).

Objectives, in strict priority order:

1. emergency door-to-CT: solved first (lexicographic stage 1); stage 2 keeps it
   within ``tie_tolerance`` of the optimum, and emergency readiness / changeover
   tie-breakers dominate everything else inside that tolerance;
2. priority-weighted waiting time (plus a soft maximum-wait rule);
3. machine idle gaps;
4. protocol / contrast changeover (smart batching);
5. disruption of existing appointments (time shift and machine moves);
6. overtime past the operating window.

Rolling horizon: only the first ``window`` unstarted exams (plus all
emergencies) are optimised jointly; the remainder is appended by the greedy
list scheduler. This bounds solve time for 200+ patient days.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from ortools.sat.python import cp_model

from app.core import catalog as C
from app.scheduler.heuristic import default_order, greedy_schedule
from app.scheduler.types import Job, MachineState, Placement, Solution, allowed_machines

S = 10  # solver resolution: 0.1 minute


@dataclass
class Weights:
    wait: int = 10
    idle: int = 3
    changeover: int = 4
    disruption: int = 1
    move: int = 60
    overtime: int = 1
    lane: int = 20
    max_wait: int = 200
    tie: int = 100_000


def _up(v: float) -> int:
    return int(math.ceil(v * S - 1e-9))


def _add_integer_hint(model: cp_model.CpModel, placements: list, jobs: list[Job], machines: dict[str, MachineState],
                      now: float, starts: dict, x: dict, dur: dict, circuit_lits: dict) -> dict[int, tuple[str, int]]:
    """Hint the greedy schedule re-timed on the model's integer grid.

    Rounding each start, duration and changeover up independently can make consecutive greedy jobs overlap by a
    grid step, and CP-SAT then discards the whole hint. Re-sequencing on the grid (and hinting the circuit arcs)
    gives a complete, feasible hint, so the solver never returns worse than the greedy schedule.
    Returns the hinted (machine, integer start) per exam.
    """
    jobmap = {j.exam_id: j for j in jobs}
    hinted: dict[int, tuple[str, int]] = {}
    for m, ms in machines.items():
        seq = sorted((p for p in placements if p.machine_id == m and (p.exam_id, m) in x), key=lambda p: p.start)
        avail = _up(max(now, ms.available_at))
        downs = sorted((_up(max(a, now)), _up(b)) for a, b in ms.down_windows if b > now)
        prev, t_end, placed = None, avail, []
        for p in seq:
            j = jobmap[p.exam_id]
            if prev is None:
                lo = avail + _up(C.changeover_min(ms.spec, ms.last_protocol, ms.last_contrast, j.protocol, j.contrast))
            else:
                lo = t_end + _up(C.changeover_min(ms.spec, prev.protocol, prev.contrast, j.protocol, j.contrast))
            st = max(_up(p.start), lo, _up(max(now, ms.available_at, j.release_on(m))),
                     _up(max(now, min(j.release_on(mm) for mm in j.durations if (j.exam_id, mm) in x))))
            d = dur[j.exam_id, m]
            for lo_d, hi_d in downs:
                if hi_d > lo_d and st < hi_d and st + d > lo_d:
                    st = hi_d
            model.AddHint(starts[j.exam_id], st)
            hinted[j.exam_id] = (m, st)
            for mm in machines:
                if (j.exam_id, mm) in x:
                    model.AddHint(x[j.exam_id, mm], 1 if mm == m else 0)
            placed.append(j.exam_id)
            prev, t_end = j, st + d
        lits = circuit_lits.get(m)
        if not lits:
            continue
        model.AddHint(lits["empty"], 0 if placed else 1)
        for eid, lit in lits["first"].items():
            model.AddHint(lit, 1 if placed and placed[0] == eid else 0)
        for eid, lit in lits["last"].items():
            model.AddHint(lit, 1 if placed and placed[-1] == eid else 0)
        consecutive = set(zip(placed, placed[1:]))
        for pair, lit in lits["arc"].items():
            model.AddHint(lit, 1 if pair in consecutive else 0)
    return hinted


def optimize(jobs: list[Job], machines: dict[str, MachineState], now: float, *, quantile: str = "p80",
             weights: Weights | None = None, time_limit: float = 4.0, workers: int = 8, window: int = 30,
             op_end: float = C.OPERATING_END_MIN, tie_tolerance: float = 1.0,
             emergency_penalty: dict[tuple[int, str], float] | None = None, seed: int = 0,
             deterministic: bool = False) -> Solution:
    w = weights or Weights()
    t0 = time.perf_counter()
    ordered = default_order(jobs)
    emergencies = [j for j in ordered if j.is_emergency]
    others = [j for j in ordered if not j.is_emergency]
    win = emergencies + others[: max(0, window - len(emergencies))]
    rest = others[max(0, window - len(emergencies)):]
    notes: list[str] = []
    if not win:
        return Solution([], "EMPTY", window_size=0)

    model = cp_model.CpModel()
    horizon = _up(max(op_end, now) + 24 * 60)
    starts: dict[int, cp_model.IntVar] = {}
    x: dict[tuple[int, str], cp_model.IntVar] = {}
    dur: dict[tuple[int, str], int] = {}
    per_machine: dict[str, list[Job]] = {m: [] for m in machines}
    feasible_jobs: list[Job] = []

    for j in win:
        opts = allowed_machines(j, machines)
        if not opts:
            notes.append(f"exam {j.exam_id} skipped: no compatible machine")
            continue
        feasible_jobs.append(j)
        lb = _up(max(now, min(j.release_on(m) for m in opts)))
        s = model.NewIntVar(lb, horizon, f"s_{j.exam_id}")
        starts[j.exam_id] = s
        lits = []
        for m in opts:
            ms = machines[m]
            lit = model.NewBoolVar(f"x_{j.exam_id}_{m}")
            d = max(1, _up(j.durations[m].q(quantile)))
            x[j.exam_id, m], dur[j.exam_id, m] = lit, d
            model.Add(s >= _up(max(now, ms.available_at, j.release_on(m)))).OnlyEnforceIf(lit)
            per_machine[m].append(j)
            lits.append(lit)
        model.AddExactlyOne(lits)

    end_vars: dict[str, cp_model.IntVar] = {}
    circuit_lits: dict[str, dict] = {}
    overtime_vars: list[cp_model.IntVar] = []
    changeover_terms: list = []
    for m, mjobs in per_machine.items():
        ms = machines[m]
        avail = _up(max(now, ms.available_at))
        intervals = [model.NewOptionalFixedSizeIntervalVar(starts[j.exam_id], dur[j.exam_id, m], x[j.exam_id, m],
                                                           f"iv_{j.exam_id}_{m}") for j in mjobs]
        for a, b in ms.down_windows:
            if b > now:
                lo, hi = _up(max(a, now)), _up(b)
                if hi > lo:
                    intervals.append(model.NewIntervalVar(lo, hi - lo, hi, f"down_{m}_{a}"))
        if intervals:
            model.AddNoOverlap(intervals)
        end_m = model.NewIntVar(avail, horizon, f"end_{m}")
        end_vars[m] = end_m
        if not mjobs:
            continue
        empty = model.NewBoolVar(f"empty_{m}")
        circuit_lits[m] = {"empty": empty, "first": {}, "last": {}, "arc": {}}
        arcs = [(0, 0, empty)]
        for i, j in enumerate(mjobs, start=1):
            sj, lit = starts[j.exam_id], x[j.exam_id, m]
            model.Add(end_m >= sj + dur[j.exam_id, m]).OnlyEnforceIf(lit)
            first = model.NewBoolVar(f"first_{m}_{j.exam_id}")
            co0 = C.changeover_min(ms.spec, ms.last_protocol, ms.last_contrast, j.protocol, j.contrast)
            model.Add(sj >= avail + _up(co0)).OnlyEnforceIf(first)
            if co0 > 0:
                changeover_terms.append((first, _up(co0) + 5))
            last = model.NewBoolVar(f"last_{m}_{j.exam_id}")
            circuit_lits[m]["first"][j.exam_id] = first
            circuit_lits[m]["last"][j.exam_id] = last
            arcs.append((0, i, first))
            arcs.append((i, 0, last))
            arcs.append((i, i, lit.Not()))
        for i, a in enumerate(mjobs, start=1):
            for k, b in enumerate(mjobs, start=1):
                if i == k:
                    continue
                arc = model.NewBoolVar(f"arc_{m}_{a.exam_id}_{b.exam_id}")
                circuit_lits[m]["arc"][a.exam_id, b.exam_id] = arc
                co = C.changeover_min(ms.spec, a.protocol, a.contrast, b.protocol, b.contrast)
                model.Add(starts[b.exam_id] >= starts[a.exam_id] + dur[a.exam_id, m] + _up(co)).OnlyEnforceIf(arc)
                if co > 0:
                    changeover_terms.append((arc, _up(co) + 5))
                arcs.append((i, k, arc))
        model.AddCircuit(arcs)
        ot = model.NewIntVar(0, horizon, f"ot_{m}")
        model.Add(ot >= end_m - _up(op_end))
        overtime_vars.append(ot)

    # Stage 1: emergency door-to-CT ----------------------------------------------------------
    em_in_model = [j for j in feasible_jobs if j.is_emergency]
    door_terms = []
    for e in em_in_model:
        door_terms.append(starts[e.exam_id])
        for m in machines:
            if (e.exam_id, m) in x:
                door_terms.append(_up(e.durations[m].pre_scan) * x[e.exam_id, m])
    door_const = sum(_up(e.door_at if e.door_at is not None else e.release) for e in em_in_model)

    hint = greedy_schedule(feasible_jobs, machines, now, quantile=quantile)
    hinted = _add_integer_hint(model, hint.placements, feasible_jobs, machines, now, starts, x, dur, circuit_lits)

    def make_solver(limit: float) -> cp_model.CpSolver:
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = max(1, workers)
        solver.parameters.random_seed = seed
        if deterministic:
            # Bound the search by work done, not by wall-clock time, and interleave the workers in one thread, so
            # the same input gives the same plan under any CPU load (the wall-clock limit is only a safety net).
            solver.parameters.max_deterministic_time = max(0.2, limit)
            solver.parameters.interleave_search = True
            solver.parameters.max_time_in_seconds = max(30.0, 20 * limit)
        else:
            solver.parameters.max_time_in_seconds = max(0.2, limit)
        return solver

    stage1_status = None
    door_opt = None
    if em_in_model:
        model.Minimize(sum(door_terms))
        s1 = make_solver(min(1.5, time_limit / 2))
        st = s1.Solve(model)
        stage1_status = s1.StatusName(st)
        if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            door_opt = int(s1.ObjectiveValue())
            model.Add(sum(door_terms) <= door_opt + _up(tie_tolerance) * len(em_in_model))
            model.ClearHints()
            for j in feasible_jobs:
                model.AddHint(starts[j.exam_id], s1.Value(starts[j.exam_id]))
                for m in machines:
                    if (j.exam_id, m) in x:
                        model.AddHint(x[j.exam_id, m], s1.Value(x[j.exam_id, m]))
            # complete hint (circuit literals too) so stage 2 starts from the stage-1 solution
            for lits in circuit_lits.values():
                model.AddHint(lits["empty"], s1.Value(lits["empty"]))
                for group in ("first", "last", "arc"):
                    for lit in lits[group].values():
                        model.AddHint(lit, s1.Value(lit))

    if em_in_model and door_opt is None and all(e.exam_id in hinted for e in em_in_model):
        # Stage 1 found nothing in its budget (e.g. CPU load). Without a bound, stage 2 — which does not weigh
        # door-to-CT — could push emergencies back. The greedy hint is feasible, so its door-to-CT total is a
        # safe bound: emergencies are never placed later in total than the greedy schedule would place them.
        hint_door = sum(hinted[e.exam_id][1] + _up(e.durations[hinted[e.exam_id][0]].pre_scan) for e in em_in_model)
        model.Add(sum(door_terms) <= hint_door)
        notes.append("stage 1 found no solution in its time budget; emergency door-to-CT bounded by the greedy plan")

    # Stage 2: weighted secondary objectives -----------------------------------------------------
    terms = []
    pen = emergency_penalty or {}
    for e in em_in_model:
        for m in machines:
            if (e.exam_id, m) in x and pen.get((e.exam_id, m), 0) > 0:
                terms.append(w.tie * _up(pen[e.exam_id, m]) * x[e.exam_id, m])
    for j in feasible_jobs:
        s = starts[j.exam_id]
        if j.is_emergency:
            continue
        rel = int(math.floor(j.release * S))
        pw = C.PRIORITY_WEIGHT.get(j.priority, 1)
        terms.append(w.wait * pw * (s - rel))
        excess = model.NewIntVar(0, horizon, f"excess_{j.exam_id}")
        model.Add(excess >= s - _up(j.release + j.max_wait))
        terms.append(w.max_wait * excess)
        if j.prior_start is not None:
            dev = model.NewIntVar(0, horizon, f"dev_{j.exam_id}")
            model.AddAbsEquality(dev, s - int(round(j.prior_start * S)))
            terms.append(w.disruption * dev)
        for m in machines:
            if (j.exam_id, m) not in x:
                continue
            if j.prior_machine is not None and m != j.prior_machine:
                terms.append(w.move * x[j.exam_id, m])
            if m != j.preferred_machine:
                terms.append(w.lane * x[j.exam_id, m])
    for m, end_m in end_vars.items():
        busy = sum(dur[j.exam_id, m] * x[j.exam_id, m] for j in per_machine[m])
        terms.append(w.idle * (end_m - busy))
    for lit, cost in changeover_terms:
        terms.append(w.changeover * cost * lit)
    for ot in overtime_vars:
        terms.append(w.overtime * ot)
    model.Minimize(sum(terms))
    solver = make_solver(time_limit)
    status = solver.Solve(model)
    status_name = solver.StatusName(status)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        notes.append(f"CP-SAT returned {status_name}; using greedy fallback")
        sol = greedy_schedule(jobs, machines, now, quantile=quantile)
        sol.status = "HEURISTIC_FALLBACK"
        sol.notes += notes
        sol.solve_ms = (time.perf_counter() - t0) * 1000
        return sol

    placements: list[Placement] = []
    for j in feasible_jobs:
        m = next(m for m in machines if (j.exam_id, m) in x and solver.Value(x[j.exam_id, m]))
        st = solver.Value(starts[j.exam_id]) / S
        jd = j.durations[m]
        placements.append(Placement(j.exam_id, m, 0, st, st + jd.q(quantile), jd.p50, jd.p90, st + jd.pre_scan))
    # sequence numbers + realised changeovers
    jobs_by_id = {j.exam_id: j for j in jobs}
    start_state: dict[str, tuple[float, str | None, bool | None]] = {}
    seq_offset: dict[str, int] = {}
    for m, ms in machines.items():
        seq = sorted((p for p in placements if p.machine_id == m), key=lambda p: p.start)
        lp, lc = ms.last_protocol, ms.last_contrast
        for i, p in enumerate(seq):
            jb = jobs_by_id[p.exam_id]
            p.sequence = i
            p.changeover = C.changeover_min(ms.spec, lp, lc, jb.protocol, jb.contrast)
            lp, lc = jb.protocol, jb.contrast
        if seq:
            start_state[m] = (seq[-1].end, lp, lc)
        seq_offset[m] = len(seq)
    if rest:
        tail = greedy_schedule(rest, machines, now, quantile=quantile, ordered=True, start_state=start_state,
                               seq_offset=seq_offset)
        placements += tail.placements
        notes += tail.notes
    return Solution(
        placements, status_name,
        objective={"solver_objective": solver.ObjectiveValue(), "best_bound": solver.BestObjectiveBound(),
                   "stage1_status": stage1_status,
                   "stage1_door_to_ct_min": round(door_opt / S - door_const / S, 2) if door_opt is not None else None},
        solve_ms=round((time.perf_counter() - t0) * 1000, 1), window_size=len(feasible_jobs), notes=notes)
