"""Builders for scheduler unit tests (no database)."""

from __future__ import annotations

from app.ai.duration import BaselineDurationModel, DurationInput
from app.core import catalog as C
from app.scheduler.types import Job, JobDuration, MachineState
from app.simulation.synthetic import SynthExam

SPECS = C.default_machine_specs()
MODEL = BaselineDurationModel(SPECS)


def job_for(ex: SynthExam, release: float, *, emergency: bool = False, door: float | None = None) -> Job:
    durs = {}
    for m, spec in SPECS.items():
        ok, _ = C.compatibility(spec, protocol=ex.protocol, contrast=ex.contrast, category=ex.patient.category,
                                mobility=ex.patient.mobility, weight_kg=ex.patient.weight_kg)
        if not ok:
            continue
        p = MODEL.predict(DurationInput(ex.protocol, ex.contrast, ex.patient.mobility, ex.patient.category,
                                        ex.patient.isolation, m, False, ex.emergency_type))
        durs[m] = JobDuration(p.p50, p.p80, p.p90, p.phases["pre_scan"]["p50"])
    j = Job(exam_id=ex.index, label=ex.patient.pseudo_id, protocol=ex.protocol, contrast=ex.contrast,
            priority=ex.priority, category=ex.patient.category, mobility=ex.patient.mobility,
            isolation=ex.patient.isolation, weight_kg=ex.patient.weight_kg, release=release, durations=durs,
            preferred_machine=C.lane_machine(ex.preferred_lane), is_emergency=emergency, door_at=door,
            max_wait=C.MAX_WAIT_MIN[ex.priority])
    if emergency:
        j.release_by_machine = {m: door + SPECS[m].transport_from_ed_min for m in durs}
    return j


def machines(now: float, *, ct1_free_in: float, ct2_free_in: float, ct1_busy: bool = True, ct2_busy: bool = True,
             spread: float = 2.0) -> dict[str, MachineState]:
    return {
        "CT-1": MachineState(SPECS["CT-1"], now + ct1_free_in, now + ct1_free_in + spread, "brain", False,
                             active_exam_id=9001 if ct1_busy else None, remaining_scan_p50=1.0 if ct1_busy else 0.0),
        "CT-2": MachineState(SPECS["CT-2"], now + ct2_free_in, now + ct2_free_in + spread, "cta", True,
                             active_exam_id=9002 if ct2_busy else None, remaining_scan_p50=1.0 if ct2_busy else 0.0),
    }
