"""Queue allocation, machine compatibility and conflict-free schedules at 95 / 120 / 200 patients."""

from __future__ import annotations

import pytest

from app.core import catalog as C
from app.scheduler.cpsat import optimize
from app.scheduler.heuristic import greedy_schedule
from app.scheduler.validate import validate_solution
from app.simulation.synthetic import generate_cohort
from app.tests.helpers import SPECS, job_for, machines


def test_compatibility_rules():
    ct1, ct2 = SPECS["CT-1"], SPECS["CT-2"]
    ok, why = C.compatibility(ct1, protocol="chest", contrast=False, category="ICU", mobility="icu", weight_kg=70)
    assert not ok and "ICU" in why
    assert C.compatibility(ct2, protocol="chest", contrast=False, category="ICU", mobility="icu", weight_kg=70)[0]
    assert not C.compatibility(ct1, protocol="brain", contrast=False, category="OPD", mobility="ambulatory",
                               weight_kg=ct1.max_weight_kg + 5)[0]
    assert C.compatibility(ct2, protocol="brain", contrast=False, category="OPD", mobility="ambulatory",
                           weight_kg=ct1.max_weight_kg + 5)[0]


def test_lane_preference_is_dynamic_not_hardcoded():
    lane = C.preferred_lane
    assert lane(contrast=False, category="OPD", mobility="ambulatory", isolation=False) == "fast_track"
    assert lane(contrast=True, category="TRANSFER", mobility="stretcher", isolation=False) == "complex"
    assert lane(contrast=False, category="ICU", mobility="icu", isolation=False) == "complex"


@pytest.mark.parametrize("n", [95, 120, 200])
def test_every_patient_scheduled_once_without_conflicts(n):
    cohort = generate_cohort(n, seed=1000 + n)
    now = 8 * 60.0
    jobs = [job_for(ex, now + 6.5 * i * 95 / n) for i, ex in enumerate(cohort)]
    ms = machines(now, ct1_free_in=0, ct2_free_in=0, ct1_busy=False, ct2_busy=False)
    for sol in (greedy_schedule(jobs, ms, now), optimize(jobs, ms, now, time_limit=1.5, window=20)):
        assert validate_solution(jobs, ms, sol, now) == [], sol.status
        ids = [p.exam_id for p in sol.placements]
        assert len(ids) == len(set(ids)) == n
        by = sol.by_exam()
        for j in jobs:
            if j.category == "ICU" or j.mobility == "icu":
                assert by[j.exam_id].machine_id == "CT-2"
        used = {p.machine_id for p in sol.placements}
        assert used == {"CT-1", "CT-2"}  # both lanes carry load
        load = {m: sum(p.p50 for p in sol.placements if p.machine_id == m) for m in used}
        assert max(load.values()) / min(load.values()) < 1.6, load  # no lane is left nearly idle


def test_room_occupancy_components_no_double_counted_prep():
    from app.ai.duration import BaselineDurationModel, DurationInput

    m = BaselineDurationModel(SPECS)
    bay = m.predict(DurationInput("abdomen", True, "ambulatory", "OPD", machine_id="CT-1", iv_in_room=False))
    room = m.predict(DurationInput("abdomen", True, "ambulatory", "OPD", machine_id="CT-1", iv_in_room=True))
    names = {c["name"].split(" (")[0] for c in bay.as_dict()["components"]}
    assert {"positioning", "scan", "turnover"} <= names
    assert not any("prep_bay" in n or "gown" in n for n in names)  # external prep is not room time
    assert room.p50 > bay.p50  # in-room IV adds occupancy only when it happens in the room
