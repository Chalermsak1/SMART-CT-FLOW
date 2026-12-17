"""In-memory discrete-event simulation of a CT day (Digital Twin, Shadow replay, scale tests).

Two policies on an identical synthetic cohort:

* traditional — fixed 15-min slots, static lanes, strict FIFO, IV cannulation in
  the room, manual transfer registration, emergencies wait for triage+transport
  and then take the first free machine;
* smart — predicted-duration packing across both lanes (if lane splitting),
  personalised arrival times, prep bay (IV outside the room), call-the-next-ready
  patient, dynamic lane assist, emergency routing analysis (Case 1/2) with a
  modelled 1-minute human approval, reservation hold so an approved emergency is
  not blocked by a routine patient started just before it, ETA-synced transfers.

Ground truth comes from ``synthetic.Truth``; decisions only use predictions.
"""

from __future__ import annotations

import heapq
import itertools
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from app.ai.duration import (
    BaselineDurationModel,
    DurationInput,
    baseline_spread,
    protocol_factors,
)
from app.ai.eta import EtaPrediction, internal_prep, predict_eta
from app.core import catalog as C
from app.scheduler.emergency import analyse
from app.scheduler.heuristic import greedy_schedule, pack_day
from app.scheduler.types import Job, JobDuration, MachineState
from app.simulation.synthetic import SynthExam, generate_cohort, generate_emergencies

TRAD_SLOT_MIN = 15.0
TRAD_TRIAGE_MIN = 12.0
TRAD_TRANSPORT_MIN = 4.0
TRAD_UNBRIEFED_EXTRA = 1.5
APPROVAL_LATENCY_MIN = 1.0
MANUAL_TRANSFER_COORDINATION_MIN = 10.0
DOWNTIME_APPROVAL_MIN = 2.0  # smart: the downtime re-plan is proposed at once and approved by staff


@dataclass
class DesConfig:
    n_patients: int = C.DEFAULT_PATIENTS
    emergencies: int = 4
    prep_bay: bool = True
    lane_splitting: bool = True
    eta_sync: bool = True
    seed: int = 9520
    contrast_bias: float = 0.0
    transfer_share: float = 0.05
    # Unplanned outage (room, start, end) in simulated minutes. A patient already in the room finishes; nobody new
    # starts there until it ends. Each policy learns of it after its own reaction time.
    downtime: tuple[str, float, float] | None = None
    # True room times are this multiple of the generated ones while predictions stay as they are: prediction error.
    duration_bias: float = 1.0


@dataclass(frozen=True)
class TraditionalBaseline:
    """A traditional department without Smart CT Flow (what the smart policy is compared against)."""

    name: str
    label: str
    slot_min: float = TRAD_SLOT_MIN  # fixed appointment slots
    triage_min: float = TRAD_TRIAGE_MIN  # emergency: triage, then transport, before the first free room
    transport_min: float = TRAD_TRANSPORT_MIN
    # Direct-to-CT protocol with a phone pre-alert: the emergency gets the same minute to decide and call that smart
    # spends on approval, each room's own transport time, and a briefed team (triage_min / transport_min unused).
    direct_to_ct: bool = False
    prep_bay: bool = False  # IV placed outside the scanner room
    idle_room_helps: bool = False  # an idle room takes ready patients waiting for the other one
    transfer_coordination_min: float = MANUAL_TRANSFER_COORDINATION_MIN
    transfer_preregistered: bool = False  # transfers registered from the referral phone call, before they arrive
    manual_replan_on_downtime: bool = False  # staff re-arrange both rooms' lists by hand when a room breaks
    downtime_react_min: float = 15.0  # until staff act on a breakdown

    def describe(self) -> dict:
        return asdict(self)

    def emergency_delay(self) -> dict[str, float]:
        """Minutes from an emergency's arrival until it can enter each room."""
        if self.direct_to_ct:
            return {m: APPROVAL_LATENCY_MIN + s.transport_from_ed_min for m, s in _SPECS.items()}
        return {m: self.triage_min + self.transport_min for m in _SPECS}


# The traditional policy the Digital Twin compares against.
TYPICAL = TraditionalBaseline("typical", "Typical traditional department")
# A well-run department without this software. Every process change a department can make without it is credited
# here: prep bay, staff moving patients to an idle room, pre-alerted emergencies sent straight to CT as fast as smart
# sends them, transfers registered from the referral call, and a hand re-plan when a room breaks. What remains is what
# the software adds. (An earlier version kept 6 min triage + 4 min transport and an unbriefed team, which credited
# the software with about 9 minutes of emergency door-to-CT that a protocol change would give as well.)
STRONG = TraditionalBaseline("strong", "Strong traditional department (no software)", direct_to_ct=True,
                             prep_bay=True, idle_room_helps=True, transfer_preregistered=True,
                             manual_replan_on_downtime=True)


@dataclass
class DesItem:
    key: int
    label: str
    category: str
    protocol: str
    contrast: bool
    priority: int
    mobility: str
    isolation: bool
    weight_kg: float
    preferred: str
    allowed: list[str]
    occupancy: dict[str, float]
    pre_scan: dict[str, float]
    pred_p50: dict[str, float]
    pred_pre_scan: dict[str, float]
    arrival: float = 0.0
    ready: float = 0.0
    active_prep: float = 0.0
    is_emergency: bool = False
    emergency_type: str | None = None
    door: float | None = None
    transfer_code: str | None = None
    planned_machine: str | None = None
    appointment: float | None = None


@dataclass
class DesPolicy:
    name: str
    skip_ahead: bool
    lane_assist: bool
    emergency_mode: str  # first_free | routed
    hold_for_emergency: bool
    lane_tolerance: float = C.LANE_TOLERANCE_MIN
    replan_on_downtime: bool = False  # when the outage is acted on, re-plan the waiting patients across rooms


@dataclass
class DesRecord:
    key: int
    label: str
    category: str
    protocol: str
    contrast: bool
    priority: int
    is_emergency: bool
    emergency_type: str | None
    planned_machine: str | None
    machine: str
    arrival: float
    ready: float
    active_prep: float
    room_in: float
    scan_start: float
    room_out: float
    occupancy: float
    changeover: float
    wait: float
    door_to_ct: float | None
    rerouted: bool
    transfer_code: str | None


@dataclass
class DesResult:
    policy: str
    records: list[DesRecord]
    unserved: list[int]
    metrics: dict = field(default_factory=dict)


_SPECS = C.default_machine_specs()
# The simulation predicts like the live system after it has recalibrated from completed scans (services.predictions
# .recalibrate): per-protocol P50 factors and conformal P80/P90 spread, fitted on earlier synthetic days whose seeds
# are outside the benefit study's (fit_calibration; stored so every process plans with the same model).
CALIBRATION_FILE = Path(__file__).with_name("duration_calibration.json")
CALIBRATION_FIT_SEEDS = (1001, 1030)  # normal days, the same tuning range as the day-plan slack rule


def load_calibration() -> dict | None:
    return json.loads(CALIBRATION_FILE.read_text()) if CALIBRATION_FILE.exists() else None


def _model(cal: dict | None) -> BaselineDurationModel:
    if not cal:
        return BaselineDurationModel(_SPECS)
    return BaselineDurationModel(_SPECS, calibration=cal["factors"], spread={float(q): f for q, f in cal["spread"].items()})


_MODEL = _model(load_calibration())


def _input(ex: SynthExam, mid: str, *, iv_in_room: bool) -> DurationInput:
    return DurationInput(protocol=ex.protocol, contrast=ex.contrast, mobility=ex.patient.mobility,
                         category=ex.patient.category, isolation=ex.patient.isolation, machine_id=mid,
                         iv_in_room=iv_in_room, emergency_type=ex.emergency_type,
                         prior_room_min=ex.patient.prior_room_min, weight_kg=ex.patient.weight_kg)


def _pred(ex: SynthExam, mid: str, *, iv_in_room: bool) -> tuple[float, float, float]:
    p = _MODEL.predict(_input(ex, mid, iv_in_room=iv_in_room))
    return p.p50, p.p80, p.phases.get("pre_scan", {}).get("p50", 0.0)


def fit_calibration(seeds: tuple[int, int] = CALIBRATION_FIT_SEEDS) -> dict:
    """Fit the simulation's calibration on normal days `seeds` (inclusive), from the synthetic truth alone: every
    scheduled patient's true room time in each room that can scan them, against the uncalibrated prediction. Same
    rules as the live recalibration (protocol_factors, baseline_spread). JSON-native, as stored."""
    prior = BaselineDurationModel(_SPECS)
    ratios: dict[str, list[float]] = {}
    xs, ys = [], []
    for seed in range(seeds[0], seeds[1] + 1):
        day = build_day(DesConfig(seed=seed))
        for ex in day.exams:
            iv = ex.iv_in_room(prep_bay=day.cfg.prep_bay)
            for mid, spec in _SPECS.items():
                ok, _ = C.compatibility(spec, protocol=ex.protocol, contrast=ex.contrast, category=ex.patient.category,
                                        mobility=ex.patient.mobility, weight_kg=ex.patient.weight_kg)
                if not ok:
                    continue
                x = _input(ex, mid, iv_in_room=iv)
                y = ex.truth.occupancy(spec, ex.protocol, iv_in_room=iv)["total"]
                ratios.setdefault(ex.protocol, []).append(y / prior.predict(x).p50)
                xs.append(x)
                ys.append(y)
    factors = {p: round(f, 4) for p, f in sorted(protocol_factors(ratios).items())}
    spread = baseline_spread(BaselineDurationModel(_SPECS, calibration=factors), xs, ys)
    return {"fit_seeds": list(seeds), "n": len(ys), "factors": factors,
            "spread": {str(q): round(f, 4) for q, f in sorted(spread.items())}}


def make_item(ex: SynthExam, *, prep_bay: bool, unbriefed_extra: float = 0.0, bias: float = 1.0) -> DesItem:
    iv_room = ex.iv_in_room(prep_bay=prep_bay)
    allowed, occ, pre, p50, ppre = [], {}, {}, {}, {}
    for mid, spec in _SPECS.items():
        ok, _ = C.compatibility(spec, protocol=ex.protocol, contrast=ex.contrast, category=ex.patient.category,
                                mobility=ex.patient.mobility, weight_kg=ex.patient.weight_kg)
        if not ok:
            continue
        allowed.append(mid)
        t = ex.truth.occupancy(spec, ex.protocol, iv_in_room=iv_room)
        occ[mid] = t["total"] * bias + unbriefed_extra
        pre[mid] = (t["positioning"] + t["setup"]) * bias + unbriefed_extra
        a, _, c = _pred(ex, mid, iv_in_room=iv_room)
        p50[mid], ppre[mid] = a, c
    return DesItem(
        key=ex.index, label=ex.patient.pseudo_id, category=ex.patient.category, protocol=ex.protocol,
        contrast=ex.contrast, priority=ex.priority, mobility=ex.patient.mobility, isolation=ex.patient.isolation,
        weight_kg=ex.patient.weight_kg, preferred=C.lane_machine(ex.preferred_lane), allowed=allowed, occupancy=occ,
        pre_scan=pre, pred_p50=p50, pred_pre_scan=ppre, is_emergency=ex.is_emergency,
        emergency_type=ex.emergency_type, door=ex.door_at, transfer_code=ex.transfer.code if ex.transfer else None)


def prep_chain(exams: list[tuple[SynthExam, float]], *, prep_bay: bool) -> dict[int, tuple[float, float]]:
    """Truth readiness given arrivals; bays are a shared resource. Returns index -> (ready, active_prep)."""
    bays = [0.0] * C.PREP_BAY_COUNT
    out = {}
    for ex, arrival in sorted(exams, key=lambda e: e[1]):
        t, active = arrival, 0.0
        for kind, uses_bay in ex.prep_plan(prep_bay=prep_bay):
            dur = ex.truth.prep.get(kind, 0.0)
            if uses_bay:
                i = int(np.argmin(bays))
                t = max(t, bays[i])
                t += dur + C.BAY_OVERHEAD_MIN
                bays[i] = t
            else:
                t += dur
            active += dur
        out[ex.index] = (t, active)
    return out


def predicted_prep_lead(ex: SynthExam, *, prep_bay: bool) -> float:
    total = 0.0
    for kind, uses_bay in ex.prep_plan(prep_bay=prep_bay):
        key = C.gown_kind(ex.protocol) if kind == "gown" else kind
        total += C.PREP[key][0] + (C.BAY_OVERHEAD_MIN if uses_bay else 0.0)
    return total


def run_des(items: dict[int, DesItem], queues: dict[str, list[int]], policy: DesPolicy, *, now: float,
            emergencies: list[DesItem], emergency_delay: dict[str, float],
            machine_free: dict[str, float] | None = None,
            last: dict[str, tuple[str | None, bool | None]] | None = None,
            down: tuple[str, float, float] | None = None, down_react: float = 0.0,
            specs: dict[str, C.MachineSpec] | None = None) -> DesResult:
    """``specs``: the rooms to simulate; the benefit study uses the two reference rooms, Shadow Mode the live ones."""
    specs = specs or _SPECS
    free = {m: (machine_free or {}).get(m, now) for m in specs}
    pred_free = dict(free)
    lastp = {m: (last or {}).get(m, (None, None)) for m in specs}
    queues = {m: list(q) for m, q in queues.items()}
    for m in specs:
        queues.setdefault(m, [])
    started: set[int] = set()
    assigned: dict[str, list[DesItem]] = {m: [] for m in specs}
    pool: list[DesItem] = []
    records: list[DesRecord] = []
    counter = itertools.count()
    heap: list = []
    for m in specs:
        heapq.heappush(heap, (free[m], next(counter), "machine", m))
    for e in emergencies:
        heapq.heappush(heap, (max(now, e.door or now), next(counter), "door", e.key))
    em_by_key = {e.key: e for e in emergencies}
    em_ready: dict[tuple[int, str], float] = {}
    down_m, down_s, down_e = down if down else (None, 0.0, 0.0)
    known_down = False  # the policy has acted on the outage
    if down:
        heapq.heappush(heap, (down_s + down_react, next(counter), "down_known", down_m))

    def is_down(m: str, t: float) -> bool:
        return m == down_m and down_s - 1e-9 <= t < down_e - 1e-9

    def known_free(m: str, t: float) -> float:
        """Earliest the policy believes room m can take someone, from its own estimates."""
        f = max(t, pred_free[m]) if free[m] > t else t
        return max(f, down_e) if known_down and m == down_m and t < down_e else f

    def ready_em(e: DesItem, m: str) -> float:
        return em_ready.get((e.key, m), (e.door or now) + emergency_delay.get(m, 0.0))

    def start(it: DesItem, m: str, t: float, rerouted: bool) -> None:
        co = C.changeover_min(specs[m], lastp[m][0], lastp[m][1], it.protocol, it.contrast)
        room_in = t + co
        scan_start = room_in + it.pre_scan[m]
        room_out = room_in + it.occupancy[m]
        wait = max(0.0, room_in - it.arrival - it.active_prep) if not it.is_emergency else max(0.0, room_in - (it.door or 0))
        records.append(DesRecord(
            key=it.key, label=it.label, category=it.category, protocol=it.protocol, contrast=it.contrast,
            priority=it.priority, is_emergency=it.is_emergency, emergency_type=it.emergency_type,
            planned_machine=it.planned_machine, machine=m, arrival=it.arrival if not it.is_emergency else (it.door or 0),
            ready=it.ready if not it.is_emergency else ready_em(it, m), active_prep=it.active_prep, room_in=room_in,
            scan_start=scan_start, room_out=room_out, occupancy=it.occupancy[m], changeover=co, wait=wait,
            door_to_ct=(scan_start - it.door) if it.is_emergency and it.door is not None else None,
            rerouted=rerouted, transfer_code=it.transfer_code))
        started.add(it.key)
        free[m] = room_out
        pred_free[m] = room_in + it.pred_p50[m]
        lastp[m] = (it.protocol, it.contrast)
        for q in queues.values():
            if it.key in q:
                q.remove(it.key)
        heapq.heappush(heap, (room_out, next(counter), "machine", m))

    def route(e: DesItem, t: float) -> str:
        if len(e.allowed) == 1:
            return e.allowed[0]
        job = Job(exam_id=e.key, label=e.label, protocol=e.protocol, contrast=e.contrast, priority=1,
                  category=e.category, mobility=e.mobility, isolation=e.isolation, weight_kg=e.weight_kg,
                  release=t, preferred_machine=e.preferred, is_emergency=True, door_at=e.door,
                  durations={m: JobDuration(e.pred_p50[m], e.pred_p50[m], e.pred_p50[m], e.pred_pre_scan[m])
                             for m in e.allowed})
        states = {}
        for m, spec in specs.items():
            busy = free[m] > t
            ahead = sum(x.pred_p50[m] for x in assigned[m])
            states[m] = MachineState(spec=spec, available_at=known_free(m, t) + ahead,
                                     available_p90=known_free(m, t) + ahead + (1.5 if busy else 0.0),
                                     last_protocol=lastp[m][0], last_contrast=lastp[m][1],
                                     active_exam_id=1 if busy else None)
        res = analyse(job, states, t)
        return res.recommended_machine or e.allowed[0]

    def replan(t: float) -> None:
        """The downtime re-plan: waiting patients, in planned order, re-assigned across rooms from the predictions
        (the broken room counts as free when its outage is expected to end)."""
        pending = sorted((items[k] for q in queues.values() for k in q if k not in started),
                         key=lambda it: (it.appointment if it.appointment is not None else it.ready, it.key))
        jobs = [Job(exam_id=it.key, label=it.label, protocol=it.protocol, contrast=it.contrast, priority=it.priority,
                    category=it.category, mobility=it.mobility, isolation=it.isolation, weight_kg=it.weight_kg,
                    release=t, preferred_machine=it.preferred,
                    durations={m: JobDuration(it.pred_p50[m], it.pred_p50[m], it.pred_p50[m], it.pred_pre_scan[m])
                               for m in it.allowed})
                for it in pending]
        states = {m: MachineState(spec=spec, available_at=known_free(m, t), available_p90=known_free(m, t),
                                  last_protocol=lastp[m][0], last_contrast=lastp[m][1]) for m, spec in specs.items()}
        sol = greedy_schedule(jobs, states, t, quantile="p50", ordered=True, lane_tolerance=policy.lane_tolerance)
        for m in specs:
            queues[m] = [p.exam_id for p in sol.machine_sequence(m)]

    def lane_candidate(m: str, t: float) -> DesItem | None:
        for o in specs:
            if o == m:
                continue
            est = max(pred_free[o], t, down_e if known_down and o == down_m and t < down_e else t)
            for k in queues[o]:
                it = items[k]
                if it.ready > t:
                    continue  # not ready yet: will not be called ahead of ready patients
                if m in it.allowed and est >= t + policy.lane_tolerance:
                    return it
                est += it.pred_p50.get(o, 0.0)
        return None

    while heap:
        t, _, kind, x = heapq.heappop(heap)
        if kind == "down_known":
            known_down = True
            pred_free[x] = max(pred_free[x], down_e)
            if policy.emergency_mode == "routed":  # re-route emergencies waiting for the broken room
                for e in list(assigned[x]):
                    assigned[x].remove(e)
                    m2 = route(e, t)
                    assigned[m2].append(e)
                    heapq.heappush(heap, (max(t, free[m2], ready_em(e, m2)), next(counter), "machine", m2))
            if policy.replan_on_downtime:
                replan(t)
            for m2 in specs:
                if m2 != x:
                    heapq.heappush(heap, (max(t, free[m2]), next(counter), "machine", m2))
            continue
        if kind == "door":
            e = em_by_key[x]
            if policy.emergency_mode == "routed":
                m = route(e, t)
                assigned[m].append(e)
                heapq.heappush(heap, (max(t, free[m], ready_em(e, m)), next(counter), "machine", m))
            else:
                pool.append(e)
                for m in specs:
                    if m in e.allowed:
                        heapq.heappush(heap, (max(t, free[m], ready_em(e, m)), next(counter), "machine", m))
            continue
        m = x
        if free[m] > t + 1e-9:
            continue
        if is_down(m, t):
            heapq.heappush(heap, (down_e, next(counter), "machine", m))
            continue
        ems = assigned[m] if policy.emergency_mode == "routed" else [e for e in pool if m in e.allowed]
        ready_now = [e for e in ems if ready_em(e, m) <= t + 1e-9]
        if ready_now:
            e = min(ready_now, key=lambda e: e.door or 0)
            if policy.emergency_mode == "routed":
                assigned[m].remove(e)
            else:
                pool.remove(e)
            start(e, m, t, rerouted=False)
            continue
        q = [k for k in queues[m] if k not in started]
        cand: DesItem | None = None
        rerouted = False
        if policy.skip_ahead:
            # call the next READY patient; urgent (priority 2) before routine, then queue order
            ready_q = [(items[k].priority, i, items[k]) for i, k in enumerate(q) if items[k].ready <= t + 1e-9]
            cand = min(ready_q, key=lambda r: (r[0], r[1]))[2] if ready_q else None
        elif q and items[q[0]].ready <= t + 1e-9:
            cand = items[q[0]]
        if cand is None and policy.lane_assist:
            cand = lane_candidate(m, t)
            rerouted = cand is not None
        if cand is not None and policy.hold_for_emergency and ems:
            r = min(ready_em(e, m) for e in ems)
            if t + cand.pred_p50[m] > r:
                cand = None
        if cand is not None:
            start(cand, m, t, rerouted)
            continue
        wake = []
        if policy.skip_ahead:
            wake += [items[k].ready for k in q if items[k].ready > t]
        elif q:
            wake.append(items[q[0]].ready)
        wake += [ready_em(e, m) for e in ems if ready_em(e, m) > t]
        if policy.lane_assist:
            for o in specs:
                if o != m:
                    wake += [items[k].ready for k in queues[o] if items[k].ready > t and m in items[k].allowed]
                    if any(items[k].ready <= t and m in items[k].allowed for k in queues[o]) and t < 26 * 60:
                        wake.append(t + 1.0)
        wake = [w for w in wake if w > t + 1e-9]
        if wake:
            heapq.heappush(heap, (min(wake), next(counter), "machine", m))
    unserved = [k for q in queues.values() for k in q if k not in started]
    unserved += [e.key for e in emergencies if e.key not in started]
    return DesResult(policy.name, sorted(records, key=lambda r: r.room_in), sorted(set(unserved)))


TRADITIONAL = DesPolicy("traditional", skip_ahead=False, lane_assist=False, emergency_mode="first_free",
                        hold_for_emergency=False)


def smart_policy(lane_splitting: bool) -> DesPolicy:
    return DesPolicy("smart", skip_ahead=True, lane_assist=lane_splitting, emergency_mode="routed",
                     hold_for_emergency=True, replan_on_downtime=True)


@dataclass
class Day:
    cfg: DesConfig
    exams: list[SynthExam]
    emergencies: list[SynthExam]

    @property
    def fingerprint(self) -> str:
        import hashlib

        h = hashlib.sha256()
        for e in self.exams + self.emergencies:
            h.update(f"{e.patient.pseudo_id}|{e.protocol}|{e.contrast}|{e.truth.scan_base:.4f}|{e.door_at}".encode())
        return h.hexdigest()[:12].upper()


def build_day(cfg: DesConfig) -> Day:
    used: set[str] = set()
    exams = generate_cohort(cfg.n_patients, cfg.seed, contrast_bias=cfg.contrast_bias,
                            transfer_share=cfg.transfer_share, used_ids=used)
    ems = generate_emergencies(cfg.emergencies, cfg.seed, used_ids=used)
    return Day(cfg, exams, ems)


def _transfer_arrival(ex: SynthExam, *, synced: bool,
                      coordination_min: float = MANUAL_TRANSFER_COORDINATION_MIN) -> float:
    tr = ex.transfer
    assert tr is not None
    depart = tr.planned_departure if synced else tr.planned_departure + coordination_min
    return depart + tr.travel_minutes()


def _transfer_eta(ex: SynthExam, cfg: DesConfig) -> EtaPrediction:
    """The CT-ready prediction the smart policy plans a transfer with, made when the referral is requested."""
    tr = ex.transfer
    assert tr is not None
    prep = internal_prep(pre_registered=cfg.eta_sync, contrast=ex.contrast, iv_in_situ=ex.patient.iv_in_situ)
    return predict_eta(now=tr.request_at, distance_km=tr.distance_km, progress_km=0.0, departed_at=None,
                       planned_departure=tr.planned_departure, prep=prep)


def simulate_traditional(day: Day, base: TraditionalBaseline = TYPICAL) -> DesResult:
    bias = day.cfg.duration_bias
    items: dict[int, DesItem] = {}
    queues: dict[str, list[int]] = {"CT-1": [], "CT-2": []}
    arrivals: list[tuple[SynthExam, float]] = []
    slot_n = {"CT-1": 0, "CT-2": 0}
    transfers = [e for e in day.exams if e.transfer]
    for ex in day.exams:
        it = make_item(ex, prep_bay=base.prep_bay, bias=bias)
        # Classic static split: contrast (and ICU) on CT-2, everything else on CT-1.
        m = "CT-2" if (ex.contrast or ex.patient.category == "ICU" or "CT-1" not in it.allowed) else "CT-1"
        it.planned_machine = m
        if ex.transfer:
            arrival = _transfer_arrival(ex, synced=False, coordination_min=base.transfer_coordination_min)
            it.appointment = None
        else:
            slot = C.OPERATING_START_MIN + base.slot_min * slot_n[m]
            slot_n[m] += 1
            it.appointment = slot
            arrival = slot - (30.0 if ex.patient.category == "OPD" else 15.0) + ex.truth.lateness
        it.arrival = arrival
        items[it.key] = it
        arrivals.append((ex, arrival))
    chain = prep_chain(arrivals, prep_bay=base.prep_bay)
    for ex in day.exams:
        it = items[ex.index]
        ready, active = chain[ex.index]
        if ex.transfer:
            reg = C.TRANSFER_REGISTRATION_PREREGISTERED_MIN if base.transfer_preregistered \
                else C.TRANSFER_REGISTRATION_MANUAL_MIN
            ready += reg
            active += reg
        it.ready, it.active_prep = ready, active
    # Static lanes in appointment order; transfers join their lane queue when they arrive.
    for m in queues:
        lane = [it for it in items.values() if it.planned_machine == m]
        lane.sort(key=lambda it: it.appointment if it.appointment is not None else it.ready)
        queues[m] = [it.key for it in lane]
    ems = [make_item(e, prep_bay=base.prep_bay, unbriefed_extra=0.0 if base.direct_to_ct else TRAD_UNBRIEFED_EXTRA,
                     bias=bias) for e in day.emergencies]
    for e in ems:
        e.arrival = e.door or 0
    delay = base.emergency_delay()
    policy = TRADITIONAL if base == TYPICAL else DesPolicy(
        "traditional_" + base.name, skip_ahead=False, lane_assist=base.idle_room_helps, emergency_mode="first_free",
        hold_for_emergency=False, replan_on_downtime=base.manual_replan_on_downtime)
    res = run_des(items, queues, policy, now=C.OPERATING_START_MIN - 60, emergencies=ems, emergency_delay=delay,
                  down=day.cfg.downtime, down_react=base.downtime_react_min)
    res.metrics = compute_metrics(res, len(transfers))
    return res


def plan_smart(day: Day) -> tuple[dict[int, DesItem], dict[str, list[int]], dict[int, float]]:
    cfg = day.cfg
    items = {ex.index: make_item(ex, prep_bay=cfg.prep_bay, bias=cfg.duration_bias) for ex in day.exams}
    specs = _SPECS
    jobs = []
    for ex in day.exams:
        it = items[ex.index]
        release = float(C.OPERATING_START_MIN)
        if ex.transfer:
            eta = _transfer_eta(ex, cfg)
            release = eta.ct_ready_p80 if cfg.eta_sync else eta.ct_ready_p80 + MANUAL_TRANSFER_COORDINATION_MIN
        durs = {}
        for m in it.allowed:
            p50, p80, pre = _pred(ex, m, iv_in_room=ex.iv_in_room(prep_bay=cfg.prep_bay))
            # The day plan packs P50 x slack (set by pack_day); live re-optimisation uses P80.
            durs[m] = JobDuration(p50, p50, p80 * 1.15, pre)
        jobs.append(Job(exam_id=ex.index, label=it.label, protocol=ex.protocol, contrast=ex.contrast,
                        priority=ex.priority, category=ex.patient.category, mobility=ex.patient.mobility,
                        isolation=ex.patient.isolation, weight_kg=ex.patient.weight_kg, release=release,
                        durations=durs, preferred_machine=it.preferred,
                        fixed_machine=None if cfg.lane_splitting else (it.preferred if it.preferred in it.allowed else None)))
    # Emergency buffer capacity: reserve expected emergency minutes by planning against slightly inflated durations.
    buffer = 1.0 + 0.012 * cfg.emergencies
    machines = {m: MachineState(spec=s, available_at=C.OPERATING_START_MIN, available_p90=C.OPERATING_START_MIN)
                for m, s in specs.items()}
    sol, _ = pack_day(jobs, machines, C.OPERATING_START_MIN, extra=buffer)
    queues = {m: [p.exam_id for p in sol.machine_sequence(m)] for m in specs}
    starts = {p.exam_id: p.start for p in sol.placements}
    for p in sol.placements:
        items[p.exam_id].planned_machine = p.machine_id
        items[p.exam_id].appointment = p.start
    return items, queues, starts


def simulate_smart(day: Day) -> DesResult:
    cfg = day.cfg
    items, queues, starts = plan_smart(day)
    arrivals = []
    by_idx = {ex.index: ex for ex in day.exams}
    for k, it in items.items():
        ex = by_idx[k]
        if ex.transfer:
            arr = _transfer_arrival(ex, synced=cfg.eta_sync)
        else:
            lead = predicted_prep_lead(ex, prep_bay=cfg.prep_bay) + (6.0 if ex.patient.category == "OPD" else 3.0)
            arr = starts[k] - lead + ex.truth.lateness
        it.arrival = arr
        arrivals.append((ex, arr))
    chain = prep_chain(arrivals, prep_bay=cfg.prep_bay)
    for k, it in items.items():
        ready, active = chain[k]
        if by_idx[k].transfer:
            reg = C.TRANSFER_REGISTRATION_PREREGISTERED_MIN if cfg.eta_sync else C.TRANSFER_REGISTRATION_MANUAL_MIN
            ready += reg
            active += reg
        it.ready, it.active_prep = ready, active
    ems = [make_item(e, prep_bay=cfg.prep_bay, bias=cfg.duration_bias) for e in day.emergencies]
    for e in ems:
        e.arrival = e.door or 0
    delay = {m: APPROVAL_LATENCY_MIN + s.transport_from_ed_min for m, s in _SPECS.items()}
    res = run_des(items, queues, smart_policy(cfg.lane_splitting), now=C.OPERATING_START_MIN - 60,
                  emergencies=ems, emergency_delay=delay, down=cfg.downtime, down_react=DOWNTIME_APPROVAL_MIN)
    res.metrics = compute_metrics(res, sum(1 for e in day.exams if e.transfer))
    return res


# A routine patient counts as delayed by the emergencies when they enter the room more than this much later than on
# the same day, with the same plan, without the emergencies.
DELAYED_BY_EMERGENCY_MIN = 5.0


def delayed_by_emergencies(res: DesResult, quiet: DesResult, *, threshold_min: float = DELAYED_BY_EMERGENCY_MIN) -> int:
    """Routine patients the emergencies pushed back: `res` is the day, `quiet` the same day and plan without its
    emergencies (same policy). Counts patients who entered the room more than `threshold_min` later, or not at all."""
    calm = {r.key: r.room_in for r in quiet.records if not r.is_emergency}
    late = sum(1 for r in res.records if not r.is_emergency and r.key in calm and r.room_in - calm[r.key] > threshold_min)
    return late + sum(1 for k in res.unserved if k in calm)


def compute_metrics(res: DesResult, n_transfers: int = 0, specs: dict[str, C.MachineSpec] | None = None) -> dict:
    recs = res.records
    routine = [r for r in recs if not r.is_emergency]
    ems = [r for r in recs if r.is_emergency]
    if not recs:
        return {"served": 0}
    day_end = max(r.room_out for r in recs)
    start = C.OPERATING_START_MIN
    span = max(1e-6, day_end - start)
    per_machine = {}
    for m in specs or _SPECS:
        mr = [r for r in recs if r.machine == m]
        busy = sum(r.room_out - r.room_in + r.changeover for r in mr)
        end = max((r.room_out for r in mr), default=start)
        per_machine[m] = {
            "exams": len(mr), "busy_min": round(busy, 1), "end": round(end, 1),
            "utilization": round(busy / span, 4), "idle_min": round(max(0.0, end - start - busy), 1),
            "overtime_min": round(max(0.0, end - C.OPERATING_END_MIN), 1),
        }
    waits = np.array([r.wait for r in routine]) if routine else np.array([0.0])
    doors = [r.door_to_ct for r in ems if r.door_to_ct is not None]
    tr = [r for r in routine if r.transfer_code]
    ops_h = span / 60
    return {
        "served": len(recs),
        "routine_served": len(routine),
        "emergencies_served": len(ems),
        "unserved": len(res.unserved),
        "avg_wait_min": round(float(waits.mean()), 2),
        "p90_wait_min": round(float(np.percentile(waits, 90)), 2),
        "max_wait_min": round(float(waits.max()), 2),
        "avg_door_to_ct_min": round(float(np.mean(doors)), 2) if doors else None,
        "max_door_to_ct_min": round(float(np.max(doors)), 2) if doors else None,
        "day_end_min": round(day_end, 1),
        "operating_hours": round(ops_h, 2),
        "throughput_per_hour": round(len(recs) / ops_h, 2),
        "within_window": sum(1 for r in recs if r.room_out <= C.OPERATING_END_MIN),
        "overtime_min": round(sum(v["overtime_min"] for v in per_machine.values()), 1),
        "idle_min": round(sum(v["idle_min"] for v in per_machine.values()), 1),
        "avg_utilization": round(float(np.mean([v["utilization"] for v in per_machine.values()])), 4),
        "lane_reroutes": sum(1 for r in recs if r.rerouted),
        "changeover_min": round(sum(r.changeover for r in recs), 1),
        "transfer_arrival_to_ct_min": round(float(np.mean([r.scan_start - r.arrival for r in tr])), 2) if tr else None,
        "machines": per_machine,
        "n_transfers": n_transfers,
    }


def prediction_coverage(day: Day, res: DesResult) -> dict:
    """How often the predictions the smart policy planned with held against the simulated truth.

    duration: true room time of each routine exam <= its predicted P80 / P90 on the room it was scanned in;
    eta: a transfer's actual CT-ready time <= the CT-ready P80 / P90 predicted when the referral was requested.
    """
    by = {ex.index: ex for ex in day.exams}
    out = {"duration_n": 0, "duration_p80": 0, "duration_p90": 0, "eta_n": 0, "eta_p80": 0, "eta_p90": 0}
    for r in res.records:
        if r.is_emergency:
            continue
        ex = by[r.key]
        p = _MODEL.predict(_input(ex, r.machine, iv_in_room=ex.iv_in_room(prep_bay=day.cfg.prep_bay)))
        out["duration_n"] += 1
        out["duration_p80"] += int(r.occupancy <= p.p80 + 1e-9)
        out["duration_p90"] += int(r.occupancy <= p.p90 + 1e-9)
        if ex.transfer:
            eta = _transfer_eta(ex, day.cfg)
            out["eta_n"] += 1
            out["eta_p80"] += int(r.ready <= eta.ct_ready_p80 + 1e-9)
            out["eta_p90"] += int(r.ready <= eta.ct_ready_p90 + 1e-9)
    return out


def compare(cfg: DesConfig) -> dict:
    day = build_day(cfg)
    trad = simulate_traditional(day)
    smart = simulate_smart(day)
    delta = {}
    for k in ("avg_wait_min", "p90_wait_min", "avg_door_to_ct_min", "operating_hours", "throughput_per_hour",
              "overtime_min", "idle_min", "avg_utilization", "transfer_arrival_to_ct_min"):
        a, b = trad.metrics.get(k), smart.metrics.get(k)
        if a is not None and b is not None:
            delta[k] = {"traditional": a, "smart": b, "change": round(b - a, 3),
                        "change_pct": round(100 * (b - a) / a, 1) if a else None}
    return {"config": asdict(cfg), "fingerprint": day.fingerprint, "traditional": trad, "smart": smart, "delta": delta}
