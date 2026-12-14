"""Independent schedule validator and objective evaluation (used before every plan is stored)."""

from __future__ import annotations

from app.core import catalog as C
from app.scheduler.types import Job, MachineState, Solution

EPS = 1e-6


def validate_solution(jobs: list[Job], machines: dict[str, MachineState], sol: Solution, now: float,
                      *, quantile: str = "p80", require_all: bool = True) -> list[str]:
    errors: list[str] = []
    jobs_by_id = {j.exam_id: j for j in jobs}
    seen: set[int] = set()
    for p in sol.placements:
        if p.exam_id in seen:
            errors.append(f"exam {p.exam_id} placed twice")
        seen.add(p.exam_id)
        j = jobs_by_id.get(p.exam_id)
        if j is None:
            errors.append(f"placement for unknown/locked exam {p.exam_id}")
            continue
        ms = machines.get(p.machine_id)
        if ms is None:
            errors.append(f"exam {p.exam_id} on unknown machine {p.machine_id}")
            continue
        if j.fixed_machine and p.machine_id != j.fixed_machine:
            errors.append(f"exam {p.exam_id} must be on {j.fixed_machine}")
        ok, why = C.compatibility(ms.spec, protocol=j.protocol, contrast=j.contrast, category=j.category,
                                  mobility=j.mobility, weight_kg=j.weight_kg)
        if not ok:
            errors.append(f"exam {p.exam_id}: {why}")
        if p.start < j.release_on(p.machine_id) - 0.11:
            errors.append(f"exam {p.exam_id} starts {p.start:.1f} before ready {j.release_on(p.machine_id):.1f}")
        if p.start < max(now, ms.available_at) - 0.11:
            errors.append(f"exam {p.exam_id} starts before {p.machine_id} is free (active scan protected)")
        for a, b in ms.down_windows:
            if p.start < b - EPS and p.end > a + EPS:
                errors.append(f"exam {p.exam_id} overlaps {p.machine_id} downtime")
    if require_all:
        missing = set(jobs_by_id) - seen
        if missing:
            errors.append(f"{len(missing)} exams unscheduled: {sorted(missing)[:8]}")
    for m, ms in machines.items():
        seq = sol.machine_sequence(m)
        lp, lc = ms.last_protocol, ms.last_contrast
        prev_end = None
        for p in seq:
            j = jobs_by_id.get(p.exam_id)
            if j is None:
                continue
            co = C.changeover_min(ms.spec, lp, lc, j.protocol, j.contrast)
            if prev_end is not None and p.start < prev_end + co - 0.11:
                errors.append(f"{m}: exam {p.exam_id} overlaps previous exam (start {p.start:.1f} < {prev_end + co:.1f})")
            prev_end = p.end
            lp, lc = j.protocol, j.contrast
    return errors


def evaluate_solution(jobs: list[Job], machines: dict[str, MachineState], sol: Solution, now: float,
                      *, op_end: float = C.OPERATING_END_MIN) -> dict:
    jobs_by_id = {j.exam_id: j for j in jobs}
    waits, weighted, door = [], 0.0, {}
    moved = shifted = 0
    shift_total = 0.0
    lane_off = 0
    changeovers = 0
    changeover_min = 0.0
    for p in sol.placements:
        j = jobs_by_id[p.exam_id]
        if j.is_emergency:
            door[j.exam_id] = round(p.scan_start - (j.door_at if j.door_at is not None else j.release), 2)
            continue
        wt = max(0.0, p.start - j.release)
        waits.append(wt)
        weighted += C.PRIORITY_WEIGHT.get(j.priority, 1) * wt
        if j.prior_machine and j.prior_machine != p.machine_id:
            moved += 1
        if j.prior_start is not None:
            d = p.start - j.prior_start
            shift_total += abs(d)
            if abs(d) >= 5:
                shifted += 1
        if p.machine_id != j.preferred_machine:
            lane_off += 1
        if p.changeover > 0:
            changeovers += 1
            changeover_min += p.changeover
    per_machine = {}
    idle_total = overtime_total = 0.0
    for m, ms in machines.items():
        seq = sol.machine_sequence(m)
        if not seq:
            per_machine[m] = {"exams": 0, "end": round(max(now, ms.available_at), 1), "idle_min": 0.0, "overtime_min": 0.0}
            continue
        end = seq[-1].end
        busy = sum(p.end - p.start for p in seq)
        idle = max(0.0, end - max(now, ms.available_at) - busy)
        ot = max(0.0, end - op_end)
        idle_total += idle
        overtime_total += ot
        per_machine[m] = {"exams": len(seq), "end": round(end, 1), "idle_min": round(idle, 1), "overtime_min": round(ot, 1)}
    return {
        "emergency_door_to_ct": door,
        "avg_wait_min": round(sum(waits) / len(waits), 2) if waits else 0.0,
        "priority_weighted_wait": round(weighted, 1),
        "idle_min": round(idle_total, 1),
        "changeovers": changeovers,
        "changeover_min": round(changeover_min, 1),
        "moved_machine": moved,
        "shifted_5min": shifted,
        "total_shift_min": round(shift_total, 1),
        "overtime_min": round(overtime_total, 1),
        "non_preferred_lane": lane_off,
        "machines": per_machine,
    }
