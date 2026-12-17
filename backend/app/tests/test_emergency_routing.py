"""Emergency routing: Case 1, Case 2 (tie-breaking), single-compatible, and CP-SAT agreement."""

from __future__ import annotations

from app.scheduler.cpsat import optimize
from app.scheduler.emergency import analyse
from app.scheduler.validate import validate_solution
from app.simulation.synthetic import generate_cohort, generate_emergencies
from app.tests.helpers import job_for, machines

NOW = 13 * 60.0


def _stroke():
    em = next(e for e in generate_emergencies(8, 5) if e.emergency_type == "stroke")
    em.patient.mobility, em.patient.category = "stretcher", "ER"
    return job_for(em, NOW, emergency=True, door=NOW)


def test_case1_routes_to_machine_free_clearly_earlier():
    for early, late in (("CT-1", "CT-2"), ("CT-2", "CT-1")):
        ms = machines(NOW, ct1_free_in=2 if early == "CT-1" else 14, ct2_free_in=2 if early == "CT-2" else 14)
        a = analyse(_stroke(), ms, NOW)
        assert a.case_type == "case1"
        assert a.recommended_machine == early, a.rationale


def test_case2_similar_completion_compares_readiness_and_changeover():
    ms = machines(NOW, ct1_free_in=5.0, ct2_free_in=5.5)
    a = analyse(_stroke(), ms, NOW)
    assert a.case_type == "case2"
    feas = {o.machine_id: o for o in a.options if o.compatible}
    best = min(o.door_to_ct_p50 for o in feas.values())
    chosen = feas[a.recommended_machine]
    assert chosen.door_to_ct_p50 - best <= a.tie_tolerance + 1e-9  # earliest feasible (within tie tolerance)
    text = " ".join(a.rationale)
    assert "remaining scan" in text and "changeover" in text and "transport" in text and "staff" in text


def test_case2_tie_broken_by_readiness_when_door_to_ct_within_tolerance():
    ms = machines(NOW, ct1_free_in=5.0, ct2_free_in=5.0)
    ms["CT-1"].available_p90 = NOW + 15.0  # CT-1 far less certain
    a = analyse(_stroke(), ms, NOW)
    feas = {o.machine_id: o for o in a.options if o.compatible}
    if abs(feas["CT-1"].door_to_ct_p50 - feas["CT-2"].door_to_ct_p50) <= a.tie_tolerance:
        assert a.recommended_machine == min(feas.values(), key=lambda o: o.door_to_ct_p90).machine_id
        assert "tie broken" in " ".join(a.rationale)


def test_single_compatible_machine_for_icu_emergency():
    em = generate_emergencies(1, 9)[0]
    em.patient.mobility = "icu"
    em.patient.category = "ICU"
    j = job_for(em, NOW, emergency=True, door=NOW)
    a = analyse(j, machines(NOW, ct1_free_in=0, ct2_free_in=20, ct1_busy=False), NOW)
    assert a.case_type == "single" and a.recommended_machine == "CT-2"


def test_down_machine_is_not_recommended():
    ms = machines(NOW, ct1_free_in=0, ct2_free_in=12, ct1_busy=False)
    ms["CT-1"].down_windows = [(NOW - 5, NOW + 30)]
    a = analyse(_stroke(), ms, NOW)
    assert a.recommended_machine == "CT-2"


def test_cpsat_respects_analysis_and_never_starts_before_room_is_free():
    cohort = generate_cohort(40, 77)
    jobs = [job_for(ex, NOW + 2.5 * i) for i, ex in enumerate(cohort)]
    for c1, c2 in ((2.0, 14.0), (5.0, 5.5)):
        ms = machines(NOW, ct1_free_in=c1, ct2_free_in=c2)
        ej = _stroke()
        a = analyse(ej, ms, NOW)
        sol = optimize(jobs + [ej], ms, NOW, time_limit=1.5, window=16, emergency_penalty=a.penalties(ej.exam_id))
        assert validate_solution(jobs + [ej], ms, sol, NOW) == []
        p = sol.by_exam()[ej.exam_id]
        assert p.machine_id == a.recommended_machine
        assert p.start >= ms[p.machine_id].available_at - 1e-6  # active scan is never interrupted
        assert p.scan_start - NOW <= min(o.door_to_ct_p50 for o in a.options if o.compatible) + 1.01


def test_analysis_accounts_for_emergencies_already_queued():
    """An earlier, already-scheduled emergency keeps its place: the estimate for a new one must include it."""
    ems = [e for e in generate_emergencies(12, 5) if e.emergency_type in ("stroke", "trauma")][:2]
    for e in ems:
        e.patient.mobility, e.patient.category = "stretcher", "ER"
    earlier = job_for(ems[0], NOW, emergency=True, door=NOW - 4)
    earlier.exam_id, earlier.release_by_machine = 70001, {m: NOW for m in earlier.durations}
    new = job_for(ems[1], NOW, emergency=True, door=NOW)
    new.release_by_machine = {m: NOW for m in new.durations}
    ms = machines(NOW, ct1_free_in=2.0, ct2_free_in=9.0)

    alone = analyse(new, ms, NOW)
    queued = analyse(new, ms, NOW, ahead=[earlier])
    assert alone.recommended_machine == "CT-1"
    taken = next(o for o in queued.options if o.emergencies_ahead == 1)
    assert taken.machine_id == "CT-1"  # the earlier emergency takes the room that frees first
    base = next(o for o in alone.options if o.machine_id == "CT-1")
    assert taken.available_at >= base.available_at + earlier.durations["CT-1"].p50 - 1e-6
    best = min((o for o in queued.options if o.compatible), key=lambda o: o.door_to_ct_p50)
    assert queued.recommended_machine == best.machine_id
    assert any("already queued" in r for r in queued.rationale)
    # P90 never below P50 once the queue is included
    assert all(o.door_to_ct_p90 >= o.door_to_ct_p50 - 1e-6 for o in queued.options if o.compatible)


def test_cpsat_never_worse_than_greedy_for_emergencies_under_short_time_limits():
    """The greedy schedule is hinted on the integer grid (complete + feasible), so even a very short solve
    must not place emergencies later than greedy beyond the stage-2 tie allowance (1 min per emergency)."""
    import random

    from app.scheduler.cpsat import optimize
    from app.scheduler.heuristic import greedy_schedule

    for k in range(8):
        rnd = random.Random(k)
        jobs = [job_for(e, NOW + rnd.uniform(0, 60)) for e in generate_cohort(rnd.randint(18, 26), 100 + k)]
        ems = []
        for i, em in enumerate(generate_emergencies(rnd.randint(2, 4), 200 + k)):
            em.patient.mobility, em.patient.category = "stretcher", "ER"
            j = job_for(em, NOW, emergency=True, door=NOW - rnd.uniform(0, 20))
            j.exam_id, j.release_by_machine = 90000 + i, {m: NOW for m in j.durations}
            ems.append(j)
        jobs += ems
        ms = machines(NOW, ct1_free_in=rnd.uniform(1, 15), ct2_free_in=rnd.uniform(1, 15))
        sol = optimize(jobs, ms, NOW, time_limit=0.3, workers=4, window=24)
        assert not validate_solution(jobs, ms, sol, NOW)
        greedy = greedy_schedule(jobs, ms, NOW, quantile="p80")

        def total(s):
            pl = s.by_exam()
            return sum(pl[j.exam_id].scan_start - j.door_at for j in ems)

        assert total(sol) <= total(greedy) + 1.0 * len(ems) + 0.5, (k, total(sol), total(greedy))


def test_emergency_proposal_invalidated_by_another_approval_is_reproposed(day, api):
    """Two emergencies proposed against the same schedule: approving the first must not orphan the second."""
    act = api("radtech", "GET", "scheduler/plans/active").json()["version"]
    a = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke"})
    b = api("er.staff", "POST", "emergencies", json={"emergency_type": "trauma"})
    assert a.status_code == 201 and b.status_code == 201, (a.text, b.text)
    a, b = a.json(), b.json()
    assert a["proposed_plan"]["based_on_version"] == act and b["proposed_plan"]["based_on_version"] == act

    ok = api("radiologist", "POST", f"emergencies/{a['id']}/approve", json={"expected_active_version": act})
    assert ok.status_code == 200, ok.text
    new_active = api("radtech", "GET", "scheduler/plans/active").json()["version"]

    b2 = api("radtech", "GET", f"emergencies/{b['id']}").json()
    assert b2["status"] == "proposed"
    assert b2["proposed_plan_id"] != b["proposed_plan_id"]  # fresh proposal, not the expired one
    old = api("radtech", "GET", f"scheduler/plans/{b['proposed_plan_id']}").json()
    assert old["status"] == "expired"
    fresh = api("radtech", "GET", f"scheduler/plans/{b2['proposed_plan_id']}").json()
    assert fresh["status"] == "proposed" and fresh["based_on_version"] == new_active
    pending = api("radtech", "GET", "queue/snapshot").json()["schedule"]["pending"]
    assert any(p["emergency_case_id"] == b["id"] for p in pending)  # still visible to approvers

    ok2 = api("radiologist", "POST", f"emergencies/{b['id']}/approve", json={"expected_active_version": new_active})
    assert ok2.status_code == 200, ok2.text
    b3 = api("radtech", "GET", f"emergencies/{b['id']}").json()
    assert b3["status"] == "approved" and b3["exam_status"] != "pending_approval"


def test_deterministic_solver_mode_returns_the_same_schedule_every_time():
    """Live solving stops on a wall-clock budget, so under CPU load it may return a different (equally valid)
    plan. Deterministic mode (tests, scenario seeding, the scenario runner) bounds work instead of time."""
    import random

    rnd = random.Random(5)
    jobs = [job_for(e, NOW + rnd.uniform(0, 60)) for e in generate_cohort(24, 105)]
    ms = machines(NOW, ct1_free_in=4, ct2_free_in=9)
    plans = []
    for _ in range(3):
        sol = optimize(jobs, ms, NOW, time_limit=0.5, workers=8, window=24, deterministic=True)
        assert not validate_solution(jobs, ms, sol, NOW)
        plans.append(sorted((p.exam_id, p.machine_id, p.start) for p in sol.placements))
    assert plans[0] == plans[1] == plans[2]


def test_emergencies_keep_priority_when_the_first_solver_stage_times_out(monkeypatch):
    """Stage 1 (emergency door-to-CT) can run out of time under CPU load without any solution. Stage 2 must
    still never put emergencies later than the greedy warm start (which is always feasible)."""
    import random

    from ortools.sat.python import cp_model

    from app.scheduler import cpsat
    from app.scheduler.heuristic import greedy_schedule

    class StarvedFirstStage(cp_model.CpSolver):
        calls = 0

        def solve(self, model, *a, **k):  # noqa: ANN001, ANN002, ANN003
            StarvedFirstStage.calls += 1
            if StarvedFirstStage.calls % 2 == 1:  # stage 1 of each optimize() call: no time to find anything
                self.parameters.max_time_in_seconds = 1e-6
                self.parameters.max_deterministic_time = 1e-6
            return super().solve(model, *a, **k)

        Solve = solve

    monkeypatch.setattr(cpsat.cp_model, "CpSolver", StarvedFirstStage)
    for k in range(8):
        rnd = random.Random(k)
        jobs = [job_for(e, NOW + rnd.uniform(0, 60)) for e in generate_cohort(rnd.randint(18, 26), 100 + k)]
        ems = []
        for i, em in enumerate(generate_emergencies(rnd.randint(2, 4), 200 + k)):
            em.patient.mobility, em.patient.category = "stretcher", "ER"
            j = job_for(em, NOW, emergency=True, door=NOW - rnd.uniform(0, 20))
            j.exam_id, j.release_by_machine = 90000 + i, {m: NOW for m in j.durations}
            ems.append(j)
        jobs += ems
        ms = machines(NOW, ct1_free_in=rnd.uniform(1, 15), ct2_free_in=rnd.uniform(1, 15))
        StarvedFirstStage.calls = 0
        sol = optimize(jobs, ms, NOW, time_limit=1.0, workers=4, window=24, deterministic=True)
        assert StarvedFirstStage.calls >= 1
        assert not validate_solution(jobs, ms, sol, NOW)
        greedy = greedy_schedule(jobs, ms, NOW, quantile="p80")

        def total(s):
            pl = s.by_exam()
            return sum(pl[j.exam_id].scan_start - j.door_at for j in ems)

        assert total(sol) <= total(greedy) + 1.0 * len(ems) + 0.5, (k, sol.status, total(sol), total(greedy))


def test_an_emergency_is_not_approved_onto_a_room_that_broke_after_the_proposal(day, api):
    """Hazard H-04: the room recommended for an emergency goes down while the proposal waits for approval."""
    act = api("radtech", "GET", "scheduler/plans/active").json()["version"]
    case = api("er.staff", "POST", "emergencies", json={"emergency_type": "stroke"})
    assert case.status_code == 201, case.text
    case = case.json()
    room = case["recommended_machine"]
    down = api("radtech", "PUT", f"machines/{room}/status", json={"status": "down", "reason": "tube fault"})
    assert down.status_code == 200, down.text

    r = api("radiologist", "POST", f"emergencies/{case['id']}/approve", json={"expected_active_version": act})
    assert r.status_code == 422 and r.json()["error"]["code"] == "safety_violation", r.text
    assert room in r.json()["error"]["message"]
    after = api("radtech", "GET", f"emergencies/{case['id']}").json()
    assert after["status"] != "approved"
    assert api("radtech", "GET", "scheduler/plans/active").json()["version"] == act  # nothing committed
