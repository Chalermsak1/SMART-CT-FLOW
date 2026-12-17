"""Queue allocation, machine compatibility and conflict-free schedules at 95 / 120 / 200 patients."""

from __future__ import annotations

from itertools import pairwise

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


def _idle_gaps(sol, mid: str) -> list[float]:
    st = sorted((p.start, p.end) for p in sol.placements if p.machine_id == mid)
    return [b[0] - a[1] for a, b in pairwise(st)]


def test_a_patient_released_late_does_not_hold_up_the_patients_listed_after_it():
    # A transfer that cannot be CT-ready before 13:00, listed early in a fixed-order day plan, used to fix the
    # scanner's timeline at 13:00: everyone listed after it waited, leaving a hole of hours (DES days with 4-9 h holes).
    now = 8 * 60.0
    jobs = [job_for(ex, now) for ex in generate_cohort(95, seed=7)]
    late = jobs[2]
    late.release = 13 * 60.0
    ms = machines(now, ct1_free_in=0, ct2_free_in=0, ct1_busy=False, ct2_busy=False)
    sol = greedy_schedule(jobs, ms, now, ordered=True)
    assert validate_solution(jobs, ms, sol, now) == []
    by = {p.exam_id: p for p in sol.placements}
    assert by[late.exam_id].start >= late.release  # its release is respected
    assert by[late.exam_id].start < 14 * 60  # and it is not pushed to the end of the day either
    for mid in ms:
        assert max(_idle_gaps(sol, mid)) < 10, mid  # changeover only: no scanner idles while patients wait
    others = [j.exam_id for j in jobs if j is not late]
    ct1 = [p.exam_id for p in sorted(sol.placements, key=lambda p: p.start) if p.machine_id == "CT-1"]
    assert [e for e in others if e in ct1] == [e for e in ct1 if e != late.exam_id]  # list order kept


def test_emergency_reservation_hold_is_kept_in_ordered_plans():
    # Guard for the fix above: an approved emergency is never deferred. Its scanner is held for its arrival and no
    # routine patient is slipped in front of it.
    now = 8 * 60.0
    cohort = generate_cohort(12, seed=3)
    em = job_for(cohort[0], now + 20, emergency=True, door=now + 20)
    jobs = [em] + [job_for(ex, now) for ex in cohort[1:]]
    ms = machines(now, ct1_free_in=0, ct2_free_in=0, ct1_busy=False, ct2_busy=False)
    sol = greedy_schedule(jobs, ms, now, ordered=True)
    assert validate_solution(jobs, ms, sol, now) == []
    em_p = next(p for p in sol.placements if p.exam_id == em.exam_id)
    assert em_p.start <= em.release_on(em_p.machine_id) + 1e-6
    same_room = [p for p in sol.placements if p.machine_id == em_p.machine_id and p.exam_id != em.exam_id]
    assert same_room and all(p.start >= em_p.end - 1e-6 for p in same_room)


def test_day_plan_turns_spare_hours_into_slack_but_never_plans_past_the_target():
    # Booking every room back to back at ~100% of expected room time made small overruns pile up all afternoon.
    from app.scheduler.heuristic import pack_day

    now = 8 * 60.0

    def day(n: int):
        jobs = [job_for(ex, now) for ex in generate_cohort(n, seed=5)]
        ms = machines(now, ct1_free_in=0, ct2_free_in=0, ct1_busy=False, ct2_busy=False)
        sol, slack = pack_day(jobs, ms, now)
        assert validate_solution(jobs, ms, sol, now) == []
        by = {j.exam_id: j for j in jobs}
        for p in sol.placements:  # planned room time = P50 x the chosen slack
            assert p.end - p.start == pytest.approx(by[p.exam_id].durations[p.machine_id].p50 * slack)
        return max(p.end for p in sol.placements), slack

    end, slack = day(60)
    assert slack == C.DAY_PLAN_SLACKS[0] and end <= C.DAY_PLAN_TARGET_END_MIN  # light day: the most slack
    end, slack = day(140)
    # A day that cannot fit by the target is not crammed below P50 x 1.15: booking at about 100% of expected room
    # time doubled routine waits on high-volume days and still ran late. The plan runs past the target instead.
    assert slack == pytest.approx(1.15) and end > C.DAY_PLAN_TARGET_END_MIN
    fits = [s for s in C.DAY_PLAN_SLACKS if s < C.DAY_PLAN_SLACKS[0]]
    for n in range(80, 140, 4):  # in between: the largest slack whose plan still ends by the target
        end, slack = day(n)
        if slack in fits:
            assert end <= C.DAY_PLAN_TARGET_END_MIN
            break
    else:
        pytest.fail("no day size between light and full")
