"""Greedy list scheduling: fallback, rolling-horizon remainder and solution hints."""

from __future__ import annotations

from app.core import catalog as C
from app.scheduler.types import Job, MachineState, Placement, Solution, allowed_machines, push_past_down


# Longest a room may stand empty waiting for the next listed patient to be ready before that patient is held back.
RELEASE_WAIT_TOLERANCE_MIN = 5.0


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

    def best_option(job: Job):
        best = None
        for mid in allowed_machines(job, machines):
            ms = machines[mid]
            co = C.changeover_min(ms.spec, last[mid][0], last[mid][1], job.protocol, job.contrast)
            d = job.durations[mid].q(quantile)
            ready_room = max(free[mid] + co, now)
            start = push_past_down(max(ready_room, job.release_on(mid)), d, ms.down_windows)
            penalty = 0.0 if (job.is_emergency or job.in_lane(mid)) else lane_tolerance
            score = start + (job.durations[mid].pre_scan if job.is_emergency else 0.0) + penalty
            if best is None or score < best[0] - 1e-9:
                # idle: how long the room would stand empty only because this patient is not ready yet
                best = (score, mid, start, d, co, max(0.0, job.release_on(mid) - ready_room))
        return best

    def place(job: Job, option) -> None:
        _, mid, start, d, co, _ = option
        jd = job.durations[mid]
        placements.append(Placement(job.exam_id, mid, seq[mid], start, start + d, jd.p50, jd.p90,
                                    start + jd.pre_scan, co))
        seq[mid] += 1
        free[mid] = start + d
        last[mid] = (job.protocol, job.contrast)

    # A patient who cannot be ready until long after their room frees up (e.g. an incoming transfer) is held back
    # instead of fixing the room's timeline at their ready time: the room keeps taking the patients listed after
    # them, and they are placed as soon as the room's timeline reaches their ready time. Emergencies are never
    # held back: their room is reserved for their arrival.
    held: list[Job] = []

    def place_held_that_are_ready() -> None:
        progress = True
        while progress:
            progress = False
            for job in list(held):
                option = best_option(job)
                if option[5] <= RELEASE_WAIT_TOLERANCE_MIN:
                    held.remove(job)
                    place(job, option)
                    progress = True

    for job in (jobs if ordered else default_order(jobs)):
        if not allowed_machines(job, machines):
            notes.append(f"exam {job.exam_id}: no compatible machine available")
            continue
        place_held_that_are_ready()
        option = best_option(job)
        if not job.is_emergency and option[5] > RELEASE_WAIT_TOLERANCE_MIN:
            held.append(job)
            continue
        place(job, option)
    place_held_that_are_ready()
    for job in sorted(held, key=lambda j: j.release):  # nothing left to fill the wait with
        place(job, best_option(job))
    return Solution(placements, "HEURISTIC", notes=notes)


def pack_day(jobs: list[Job], machines: dict[str, MachineState], start: float, *, extra: float = 1.0,
             slacks: tuple[float, ...] = C.DAY_PLAN_SLACKS,
             target_end: float = C.DAY_PLAN_TARGET_END_MIN) -> tuple[Solution, float]:
    """Book the day, in list order, with the most generous slack whose plan still ends by `target_end`.

    Planned room time is P50 x slack (x `extra`, e.g. an emergency buffer), stored as each duration's p80, the
    quantile the day plan packs with. Booking at about 100% of expected room time lets small overruns pile up; spare
    hours in the service window become slack instead. A day that does not fit even at the last (smallest) slack is
    booked at it and its plan ends after `target_end`: cramming it tighter doubled waits and still ran late.
    Returns the plan and the slack used.
    """
    sol, used = None, slacks[-1]
    for used in slacks:
        for j in jobs:
            for d in j.durations.values():
                d.p80 = d.p50 * used * extra
        sol = greedy_schedule(jobs, machines, start, quantile="p80", ordered=True)
        if max((p.end for p in sol.placements), default=start) <= target_end:
            break
    assert sol is not None
    return sol, used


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
