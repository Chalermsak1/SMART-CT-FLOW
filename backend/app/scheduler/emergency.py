"""Emergency routing analysis (Case 1 / Case 2) — explainable machine comparison.

Case 1: one machine becomes available clearly earlier -> earliest feasible machine.
Case 2: both machines are busy and finish within the similarity threshold ->
        compare remaining scan, turnover/setup, protocol compatibility, staff and
        equipment readiness, patient transport and prediction uncertainty; choose
        the earliest feasible machine, breaking ties (<= tie tolerance) by
        operational readiness (P90 door-to-CT) and then changeover cost.

The same per-machine tie-break penalty is handed to CP-SAT so the optimiser and
this explanation agree.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from app.core import catalog as C
from app.scheduler.types import Job, MachineState

SIMILARITY_MIN = 3.0
TIE_TOLERANCE_MIN = 1.0
STAFF_CALL_IN_MIN = 3.0


def emergency_ready_at(*, now: float, door: float, ed_prep_min: float, spec: C.MachineSpec) -> float:
    """When the patient can be at this room: from the door (or now), the ED readiness work, then transport.

    A room without staff on hand calls them in. At the door that call starts now and adds to the transport; with a
    pre-alert (the door is still ahead) staff are called while the patient is on the way, so only the later of the
    two counts.
    """
    call_in = 0.0 if spec.staff_ready else STAFF_CALL_IN_MIN
    at_room = max(now, door) + ed_prep_min + spec.transport_from_ed_min
    if door > now:
        return max(at_room, now + call_in)
    return at_room + call_in


@dataclass
class MachineOption:
    machine_id: str
    compatible: bool
    reason: str | None
    busy: bool
    active_label: str | None
    active_phase: str | None
    remaining_scan_min: float
    remaining_total_p50: float
    remaining_total_p90: float
    available_at: float
    available_p90: float
    changeover_min: float
    in_room_setup_min: float
    transport_min: float
    staff_ready: bool
    preferred_lane: bool
    uncertainty_min: float
    room_in_at: float
    scan_start_p50: float
    door_to_ct_p50: float
    door_to_ct_p90: float
    readiness_penalty: float
    emergencies_ahead: int = 0  # earlier queued emergencies this machine serves first (queue-aware analysis)


@dataclass
class RoutingAnalysis:
    case_type: str  # case1 | case2 | both_idle | single
    recommended_machine: str | None
    rationale: list[str]
    options: list[MachineOption]
    similarity_threshold: float
    tie_tolerance: float

    def as_dict(self) -> dict:
        d = asdict(self)
        for o in d["options"]:
            for k, v in o.items():
                if isinstance(v, float):
                    o[k] = round(v, 2)
        return d

    def penalties(self, exam_id: int) -> dict[tuple[int, str], float]:
        return {(exam_id, o.machine_id): o.readiness_penalty for o in self.options if o.compatible}


def _after_queued(ahead: list[Job], machines: dict[str, MachineState], now: float) -> tuple[dict, dict[str, list[str]]]:
    """Machine availability once earlier, already-scheduled emergencies are served (greedy, by door time).

    The optimizer schedules all waiting emergencies jointly; without this the per-machine estimate for a new
    emergency would ignore the ones that are already queued and look optimistic.
    """
    avail = {mid: (ms.available_at, ms.available_p90, ms.last_protocol, ms.last_contrast) for mid, ms in machines.items()}
    served: dict[str, list[str]] = {mid: [] for mid in machines}
    for e in sorted(ahead, key=lambda j: (j.door_at if j.door_at is not None else j.release, j.exam_id)):
        best = None
        for mid, ms in machines.items():
            d = e.durations.get(mid)
            if d is None or (e.fixed_machine and e.fixed_machine != mid) or any(a <= now < b for a, b in ms.down_windows):
                continue
            a50, _a90, lp, lc = avail[mid]
            co = C.changeover_min(ms.spec, lp, lc, e.protocol, e.contrast)
            start = max(now, a50 + co, e.release_on(mid))
            if best is None or start < best[1]:
                best = (mid, start, co, d)
        if best is None:
            continue
        mid, start, co, d = best
        start90 = max(now, avail[mid][1] + co, e.release_on(mid))
        avail[mid] = (start + d.p50, start90 + d.p90, e.protocol, e.contrast)
        served[mid].append(e.label)
    return avail, served


def analyse(job: Job, machines: dict[str, MachineState], now: float, *, ahead: list[Job] | None = None) -> RoutingAnalysis:
    door = job.door_at if job.door_at is not None else now
    opts: list[MachineOption] = []
    avail_q, served = _after_queued(ahead or [], machines, now)
    for mid, ms in machines.items():
        ok, why = C.compatibility(ms.spec, protocol=job.protocol, contrast=job.contrast, category=job.category,
                                  mobility=job.mobility, weight_kg=job.weight_kg)
        if any(a <= now < b for a, b in ms.down_windows):
            ok, why = False, f"{mid} is down"
        jd = job.durations.get(mid)
        transport = ms.spec.transport_from_ed_min + (0.0 if ms.spec.staff_ready else STAFF_CALL_IN_MIN)
        q50, q90, q_proto, q_contrast = avail_q[mid]
        co = C.changeover_min(ms.spec, q_proto, q_contrast, job.protocol, job.contrast)
        avail = max(now, q50)
        avail90 = max(now, q90)
        ready = emergency_ready_at(now=now, door=door, ed_prep_min=job.ed_prep_min, spec=ms.spec)
        pre = jd.pre_scan if jd else 0.0
        room_in = max(avail + co, ready)
        room_in90 = max(avail90 + co, ready)
        scan50 = room_in + pre
        d50 = scan50 - door
        d90 = room_in90 + pre * 1.4 - door
        unc = avail90 - avail
        opts.append(MachineOption(
            machine_id=mid, compatible=ok and jd is not None, reason=why, busy=ms.busy, active_label=ms.active_label,
            active_phase=ms.active_phase, remaining_scan_min=ms.remaining_scan_p50,
            remaining_total_p50=max(0.0, ms.available_at - now), remaining_total_p90=max(0.0, ms.available_p90 - now),
            available_at=avail, available_p90=avail90, changeover_min=co, in_room_setup_min=pre,
            transport_min=transport, staff_ready=ms.spec.staff_ready, preferred_lane=job.in_lane(mid),
            uncertainty_min=unc, room_in_at=room_in, scan_start_p50=scan50, door_to_ct_p50=d50, door_to_ct_p90=d90,
            # tie-break penalty: P90 risk above P50 + changeover, in minutes
            readiness_penalty=round(max(0.0, d90 - d50) + co + (0.0 if ms.spec.staff_ready else STAFF_CALL_IN_MIN), 2),
            emergencies_ahead=len(served[mid]),
        ))
    feas = [o for o in opts if o.compatible]
    rationale: list[str] = []
    if not feas:
        return RoutingAnalysis("single", None, ["no compatible machine is available"], opts, SIMILARITY_MIN, TIE_TOLERANCE_MIN)
    if len(feas) == 1:
        o = feas[0]
        bad = [x for x in opts if not x.compatible]
        rationale.append(f"only {o.machine_id} is feasible ({'; '.join(x.reason or '' for x in bad)})")
        return RoutingAnalysis("single", o.machine_id, rationale, opts, SIMILARITY_MIN, TIE_TOLERANCE_MIN)
    queued = [f"{label}→{mid}" for mid, labels in served.items() for label in labels]
    if queued:
        rationale.append(f"{len(queued)} earlier emergenc{'y is' if len(queued) == 1 else 'ies are'} already queued and keep "
                         f"their place ({', '.join(queued[:4])}{'…' if len(queued) > 4 else ''}); estimates include them")
    a, b = sorted(feas, key=lambda o: o.available_at)[:2]
    threshold = max(SIMILARITY_MIN, min(a.uncertainty_min, b.uncertainty_min))
    a_busy, b_busy = a.busy or a.emergencies_ahead > 0, b.busy or b.emergencies_ahead > 0
    if not a_busy and not b_busy:
        case = "both_idle"
        rationale.append("both rooms are free; transport, setup and readiness decide")
    elif abs(b.available_at - a.available_at) > threshold or (a_busy != b_busy):
        case = "case1"
        rationale.append(f"{a.machine_id} frees up {b.available_at - a.available_at:.1f} min sooner than {b.machine_id}")
    else:
        case = "case2"
        rationale.append(
            f"both rooms are busy and finish within {abs(b.available_at - a.available_at):.1f} min "
            f"(within {threshold:.1f} min of each other)")
        for o in (a, b):
            rationale.append(
                f"{o.machine_id}: remaining scan {o.remaining_scan_min:.1f} min, likely free in "
                f"{o.remaining_total_p50:.1f} min (almost surely under {o.remaining_total_p90:.1f} min), "
                f"changeover {o.changeover_min:.1f} min, transport {o.transport_min:.1f} min, "
                f"in-room setup {o.in_room_setup_min:.1f} min, staff {'ready' if o.staff_ready else 'not ready'}")
    ranked = sorted(feas, key=lambda o: o.door_to_ct_p50)
    best = ranked[0]
    if len(ranked) > 1 and ranked[1].door_to_ct_p50 - best.door_to_ct_p50 <= TIE_TOLERANCE_MIN:
        tied = [o for o in ranked if o.door_to_ct_p50 - best.door_to_ct_p50 <= TIE_TOLERANCE_MIN]
        tied.sort(key=lambda o: (round(o.door_to_ct_p90, 1), o.changeover_min, o.door_to_ct_p50))
        winner = tied[0]
        rationale.append(
            f"door-to-CT estimates are within {TIE_TOLERANCE_MIN:.0f} min "
            f"({', '.join(f'{o.machine_id} {o.door_to_ct_p50:.1f} min' for o in tied)}); "
            f"tie broken by room certainty (almost surely under {winner.door_to_ct_p90:.1f} min) then changeover time")
        best = winner
    else:
        rationale.append(f"earliest compatible room: {best.machine_id} (likely door-to-CT {best.door_to_ct_p50:.1f} min)")
    return RoutingAnalysis(case, best.machine_id, rationale, opts, threshold, TIE_TOLERANCE_MIN)
