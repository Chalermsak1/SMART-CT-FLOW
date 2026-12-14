"""Greedy list scheduling: fallback, rolling-horizon remainder and solution hints."""

from __future__ import annotations

from app.core import catalog as C
from app.scheduler.types import Job, MachineState, Placement, Solution, allowed_machines, push_past_down


def default_order(jobs: list[Job]) -> list[Job]:
    def key(j: Job):
        if j.is_emergency:
            return (0, j.door_at or j.release, 0)
        anchor = j.prior_start if j.prior_start is not None else j.release
        return (1, anchor, j.priority)

    return sorted(jobs, key=key)


def greedy_schedule(jobs: list[Job], machines: dict[str, MachineState], now: float, *, quantile: str = "p80",
                    lane_tolerance: float = C.LANE_TOLERANCE_MIN, ordered: bool = False,
                    start_state: dict[str, tuple[float, str | None, bool | None]] | None = None,
                    seq_offset: dict[str, int] | None = None) -> Solution:
    """Assign jobs one by one to the machine giving the earliest (lane-penalised) start.

    start_state: optional per-machine (free_at, last_protocol, last_contrast) to continue an existing sequence.
    """
    free: dict[str, float] = {}
    last: dict[str, tuple[str | None, bool | None]] = {}
    for mid, ms in machines.items():
        if start_state and mid in start_state:
            f, lp, lc = start_state[mid]
            free[mid], last[mid] = f, (lp, lc)
        else:
            free[mid], last[mid] = max(now, ms.available_at), (ms.last_protocol, ms.last_contrast)
    seq = dict(seq_offset or {mid: 0 for mid in machines})
    placements: list[Placement] = []
    notes: list[str] = []
    for job in (jobs if ordered else default_order(jobs)):
        options = allowed_machines(job, machines)
        if not options:
            notes.append(f"exam {job.exam_id}: no compatible machine available")
            continue
        best = None
        for mid in options:
            ms = machines[mid]
            co = C.changeover_min(ms.spec, last[mid][0], last[mid][1], job.protocol, job.contrast)
            d = job.durations[mid].q(quantile)
            start = max(free[mid] + co, job.release_on(mid), now)
            start = push_past_down(start, d, ms.down_windows)
            penalty = 0.0 if (job.is_emergency or mid == job.preferred_machine) else lane_tolerance
            score = start + (job.durations[mid].pre_scan if job.is_emergency else 0.0) + penalty
            if best is None or score < best[0] - 1e-9:
                best = (score, mid, start, d, co)
        _, mid, start, d, co = best
        jd = job.durations[mid]
        placements.append(Placement(job.exam_id, mid, seq[mid], start, start + d, jd.p50, jd.p90,
                                    start + jd.pre_scan, co))
        seq[mid] += 1
        free[mid] = start + d
        last[mid] = (job.protocol, job.contrast)
    return Solution(placements, "HEURISTIC", notes=notes)


def sequence_to_schedule(order: dict[str, list[Job]], machines: dict[str, MachineState], now: float, *,
                         quantile: str = "p80") -> Solution:
    """Time a fixed per-machine order (used by rollback and live projection)."""
    placements: list[Placement] = []
    for mid, jobs in order.items():
        ms = machines[mid]
        free = max(now, ms.available_at)
        lp, lc = ms.last_protocol, ms.last_contrast
        for i, job in enumerate(jobs):
            jd = job.durations[mid]
            co = C.changeover_min(ms.spec, lp, lc, job.protocol, job.contrast)
            d = jd.q(quantile)
            start = push_past_down(max(free + co, job.release_on(mid), now), d, ms.down_windows)
            placements.append(Placement(job.exam_id, mid, i, start, start + d, jd.p50, jd.p90, start + jd.pre_scan, co))
            free = start + d
            lp, lc = job.protocol, job.contrast
    return Solution(placements, "SEQUENCE")
