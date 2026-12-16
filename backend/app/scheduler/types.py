"""Solver-independent scheduling types. Times are minutes since local midnight (service day)."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core import catalog as C


@dataclass
class JobDuration:
    p50: float
    p80: float
    p90: float
    pre_scan: float  # room-in -> scan start (positioning + in-room setup), P50

    def q(self, name: str) -> float:
        return {"p50": self.p50, "p80": self.p80, "p90": self.p90}[name]


@dataclass
class Job:
    exam_id: int
    label: str
    protocol: str
    contrast: bool
    priority: int
    category: str
    mobility: str
    isolation: bool
    weight_kg: float
    release: float  # earliest room-in (predicted readiness)
    durations: dict[str, JobDuration]  # machine id -> duration on that machine
    preferred_machine: str
    is_emergency: bool = False
    door_at: float | None = None
    release_by_machine: dict[str, float] = field(default_factory=dict)  # emergencies: door + transport(m)
    ed_prep_min: float = 0.0  # emergencies: CT-readiness work still to do in the ED (IV line, screen, eGFR)
    prior_machine: str | None = None
    prior_start: float | None = None
    prior_sequence: int | None = None
    fixed_machine: str | None = None
    max_wait: float = 120.0
    lane_rooms: frozenset[str] = frozenset()  # every room of the preferred lane (default: the preferred room)

    def release_on(self, machine_id: str) -> float:
        return self.release_by_machine.get(machine_id, self.release)

    def in_lane(self, machine_id: str) -> bool:
        return machine_id == self.preferred_machine or machine_id in self.lane_rooms


@dataclass
class MachineState:
    spec: C.MachineSpec
    available_at: float  # P50 time the room is free (active scan + turnover finished)
    available_p90: float
    last_protocol: str | None = None
    last_contrast: bool | None = None
    down_windows: list[tuple[float, float]] = field(default_factory=list)
    active_exam_id: int | None = None
    active_phase: str | None = None
    active_label: str | None = None
    remaining_scan_p50: float = 0.0
    remaining_total_p50: float = 0.0
    remaining_total_p90: float = 0.0

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def busy(self) -> bool:
        return self.active_exam_id is not None


@dataclass
class Placement:
    exam_id: int
    machine_id: str
    sequence: int
    start: float
    end: float  # start + planning-quantile duration
    p50: float
    p90: float
    scan_start: float
    changeover: float = 0.0


@dataclass
class Solution:
    placements: list[Placement]
    status: str
    objective: dict = field(default_factory=dict)
    solve_ms: float = 0.0
    window_size: int = 0
    notes: list[str] = field(default_factory=list)

    def by_exam(self) -> dict[int, Placement]:
        return {p.exam_id: p for p in self.placements}

    def machine_sequence(self, machine_id: str) -> list[Placement]:
        return sorted((p for p in self.placements if p.machine_id == machine_id), key=lambda p: p.start)


def allowed_machines(job: Job, machines: dict[str, MachineState]) -> list[str]:
    if job.fixed_machine:
        return [job.fixed_machine] if job.fixed_machine in machines and job.fixed_machine in job.durations else []
    out = []
    for mid, ms in machines.items():
        if mid not in job.durations:
            continue
        ok, _ = C.compatibility(ms.spec, protocol=job.protocol, contrast=job.contrast, category=job.category,
                                mobility=job.mobility, weight_kg=job.weight_kg)
        if ok:
            out.append(mid)
    return out


def push_past_down(start: float, dur: float, windows: list[tuple[float, float]]) -> float:
    moved = True
    while moved:
        moved = False
        for a, b in windows:
            if start < b and start + dur > a:
                start = b
                moved = True
    return start
