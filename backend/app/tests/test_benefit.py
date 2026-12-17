"""Benefit evaluation: smart vs traditional over many seeded days, with the uncertainty around the numbers."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.simulation import benefit as B
from app.simulation import des
from app.simulation.des import (
    DesConfig,
    build_day,
    plan_smart,
    simulate_smart,
    simulate_traditional,
)

DOWN = ("CT-1", 600.0, 690.0)  # CT-1 out of service 10:00-11:30


# --- Baselines --------------------------------------------------------------------------------------------------

def test_typical_baseline_is_the_traditional_policy_compare_uses():
    day = build_day(DesConfig(seed=5))
    assert simulate_traditional(day).metrics == simulate_traditional(day, des.TYPICAL).metrics


def test_strong_baseline_gets_every_process_change_that_needs_no_software():
    day = build_day(DesConfig(seed=5))
    typ, strong = simulate_traditional(day, des.TYPICAL), simulate_traditional(day, des.STRONG)
    assert strong.metrics["avg_wait_min"] < typ.metrics["avg_wait_min"]
    assert strong.metrics["avg_door_to_ct_min"] < typ.metrics["avg_door_to_ct_min"]
    def occ(res) -> float:
        return sum(r.occupancy for r in res.records if not r.is_emergency)

    assert occ(strong) < occ(typ)  # IV placed in the prep bay, not in the scanner room
    assert any(r.rerouted for r in strong.records) and not any(r.rerouted for r in typ.records)
    # transfers are registered from the referral phone call, before they arrive
    unregistered = simulate_traditional(day, replace(des.STRONG, transfer_preregistered=False))
    assert strong.metrics["transfer_arrival_to_ct_min"] < unregistered.metrics["transfer_arrival_to_ct_min"] - 5


def test_strong_emergency_reaches_ct_as_fast_as_smart_when_nothing_is_in_the_way():
    """A direct-to-CT protocol with a phone pre-alert needs no software, so the strong department gets the same minute
    to decide, the same transport and a briefed team. With both rooms free, only routing and room holding could
    differ, and here they cannot: the emergency's door-to-CT and room time are the same."""
    day = build_day(DesConfig(seed=5, n_patients=1, emergencies=1))
    day.exams = []  # the emergency alone, both rooms free
    (s,) = simulate_smart(day).records
    (t,) = simulate_traditional(day, des.STRONG).records
    assert (t.machine, t.door_to_ct, t.occupancy) == pytest.approx((s.machine, s.door_to_ct, s.occupancy))
    (typ,) = simulate_traditional(day, des.TYPICAL).records
    assert typ.door_to_ct > t.door_to_ct + 10  # 12 min triage + 4 min transport, team not briefed


# --- Calibration -------------------------------------------------------------------------------------------------

def test_the_simulation_plans_with_a_calibration_fitted_on_separate_days():
    """Like the live system, which recalibrates from completed scans, the simulation predicts with per-protocol
    factors and P80/P90 spread fitted on earlier days: seeds outside the study's, from the synthetic truth alone
    (no plan involved). The stored fit must be what the code fits."""
    stored = des.load_calibration()
    lo, hi = stored["fit_seeds"]
    assert hi < 1 or lo > 200  # never the study's own days
    assert des.fit_calibration() == stored
    assert des._MODEL.calibration == stored["factors"]
    assert des._MODEL.spread == {float(q): f for q, f in stored["spread"].items()}


# --- Busy days ------------------------------------------------------------------------------------------------

def test_a_busy_day_is_not_booked_so_tight_that_routine_waits_double():
    """With 120 patients nothing fits by 19:30. Booking at about 100% of expected room time then made routine
    waits more than twice the strong department's (27 vs 12 min on tuning seeds 1001-1030). Seeds outside the
    study's 1-200."""
    diffs = []
    for seed in (1001, 1002, 1003):
        day = build_day(B.day_config("high_volume", seed))
        smart, strong = simulate_smart(day).metrics, simulate_traditional(day, des.STRONG).metrics
        diffs.append(smart["avg_wait_min"] - strong["avg_wait_min"])
        assert smart["overtime_min"] < strong["overtime_min"]  # the day still ends far sooner
    assert sum(diffs) / len(diffs) < 5.0


def test_routine_patients_delayed_by_emergencies_are_counted_against_the_same_day_without_them():
    """Who pays for the emergencies: the same day and plan replayed without them, each routine patient compared."""
    day = build_day(DesConfig(seed=5))
    quiet = replace(day, emergencies=[])
    for sim in (simulate_smart, lambda d: simulate_traditional(d, des.STRONG)):
        calm = sim(quiet)
        assert des.delayed_by_emergencies(calm, calm) == 0
        assert des.delayed_by_emergencies(sim(day), calm) > 0  # four emergencies push someone back
    row = B.run_day("normal", 5)
    assert "routine_delayed_by_emergencies" in B.METRICS
    for policy in ("smart", "typical", "strong"):
        assert isinstance(row[policy]["routine_delayed_by_emergencies"], int)


# --- CT downtime --------------------------------------------------------------------------------------------------

def test_no_patient_is_started_in_a_room_while_it_is_down():
    day = build_day(DesConfig(seed=3, downtime=DOWN))
    for res in (simulate_traditional(day), simulate_traditional(day, des.STRONG), simulate_smart(day)):
        starts = [r.room_in - r.changeover for r in res.records if r.machine == "CT-1"]
        assert not [t for t in starts if DOWN[1] - 1e-9 < t < DOWN[2] - 1e-9], res.policy
        assert not res.unserved, res.policy


def test_during_an_outage_smart_moves_waiting_patients_to_the_working_room():
    day = build_day(DesConfig(seed=3, downtime=DOWN))
    typ, smart = simulate_traditional(day), simulate_smart(day)
    moved = [r for r in smart.records if r.planned_machine == "CT-1" and r.machine == "CT-2"
             and DOWN[1] <= r.room_in <= DOWN[2]]
    assert moved
    assert not [r for r in typ.records if r.planned_machine == "CT-1" and r.machine == "CT-2"]  # static lanes


def test_an_emergency_routed_to_a_room_that_then_breaks_is_rerouted():
    for seed in range(1, 40):
        cfg = DesConfig(seed=seed)
        base = simulate_smart(build_day(cfg))
        for r in base.records:
            if not r.is_emergency or r.door_to_ct is None:
                continue
            em = next(e for e in build_day(cfg).emergencies if e.index == r.key)
            if len(des.make_item(em, prep_bay=True).allowed) < 2:
                continue
            door = r.arrival
            down = (r.machine, door + 0.5, door + 90.0)  # breaks after routing, before the patient gets there
            res = simulate_smart(build_day(DesConfig(seed=seed, downtime=down)))
            again = next(x for x in res.records if x.key == r.key)
            assert again.machine != r.machine, (seed, r.label)
            assert again.door_to_ct < 45, (seed, again.door_to_ct)
            return
    pytest.fail("no emergency allowed on both rooms in the seeds tried")


# --- Prediction error ---------------------------------------------------------------------------------------------

def test_duration_bias_lengthens_true_durations_but_not_the_plan():
    plain, slow = build_day(DesConfig(seed=4)), build_day(DesConfig(seed=4, duration_bias=1.2))
    assert plan_smart(plain)[2] == plan_smart(slow)[2]  # predictions, hence the plan, are unchanged
    a = sum(r.occupancy for r in simulate_smart(plain).records)
    b = sum(r.occupancy for r in simulate_smart(slow).records)
    assert b == pytest.approx(1.2 * a, rel=0.02)


def test_prediction_coverage_is_counted_against_the_true_durations():
    day = build_day(DesConfig(seed=4))
    res = simulate_smart(day)
    cov = des.prediction_coverage(day, res)
    routine = [r for r in res.records if not r.is_emergency]
    assert cov["duration_n"] == len(routine)
    assert 0.6 < cov["duration_p80"] / cov["duration_n"] <= cov["duration_p90"] / cov["duration_n"] <= 1.0
    assert cov["eta_n"] == sum(1 for e in day.exams if e.transfer)
    slow = build_day(DesConfig(seed=4, duration_bias=1.3))
    assert des.prediction_coverage(slow, simulate_smart(slow))["duration_p80"] < cov["duration_p80"]


# --- Study statistics ---------------------------------------------------------------------------------------------

def test_paired_summary_reports_the_mean_difference_with_a_95_interval():
    base = [30.0, 32.0, 28.0, 35.0, 31.0, 29.0, 33.0, 30.0]
    smart = [20.0, 21.0, 19.0, 26.0, 20.0, 18.0, 22.0, 21.0]
    s = B.summarize_metric(base, smart, lower_is_better=True)
    assert s["n"] == 8 and s["diff_mean"] == pytest.approx(-10.125, abs=0.01)
    lo, hi = s["diff_ci95"]
    assert -11 <= lo < -10.125 < hi <= -9
    assert s["better_share"] == 1.0
    assert s == B.summarize_metric(base, smart, lower_is_better=True)  # seeded resampling: reproducible
    s2 = B.summarize_metric([10.0, None, 12.0], [8.0, 5.0, None], lower_is_better=True)
    assert s2["n"] == 1  # days without the event (e.g. no transfer) are left out pairwise


def test_small_study_has_every_scenario_baseline_and_is_reproducible():
    a = B.run_study(days=3, first_seed=11, workers=0)
    assert set(a["scenarios"]) == set(B.SCENARIOS)
    for sc in a["scenarios"].values():
        assert len(sc["days"]) == 3
        assert set(sc["summary"]) == {"typical", "strong"}
        assert set(sc["summary"]["strong"]) == set(B.METRICS)
        assert 0 < sc["coverage"]["duration_p80"] <= sc["coverage"]["duration_p90"] <= 1
    assert a["scenarios"]["ct_down"]["days"][0]["downtime"] is not None
    assert a["sensitivity"] and all(len(v["days"]) == 3 for v in a["sensitivity"].values())
    b = B.run_study(days=3, first_seed=11, workers=0)
    assert a["scenarios"] == b["scenarios"] and a["sensitivity"] == b["sensitivity"]


def test_stored_study_matches_the_current_code():
    """The stored 200-day study must come from this code: re-simulate some of its days and compare."""
    stored = B.load_stored()
    assert stored is not None, "run scripts/benefit_study.py"
    assert stored["meta"]["days"] >= 200
    for name, sc in stored["scenarios"].items():
        for row in (sc["days"][0], sc["days"][-1]):
            assert B.run_day(name, row["seed"]) == row, (name, row["seed"])


def test_stored_format_round_trips():
    a = B.run_study(days=2, first_seed=5, workers=0)
    assert B.loads(B.dumps(a)) == __import__("json").loads(__import__("json").dumps(a))


# --- API -------------------------------------------------------------------------------------------------------------

def test_benefit_api_serves_the_stored_study_without_per_day_rows(api):
    r = api("nurse", "GET", "analytics/benefit")
    assert r.status_code == 200
    body = r.json()
    assert body["meta"]["source"] == "stored" and body["meta"]["days"] >= 200
    sc = body["scenarios"]["normal"]
    assert "days" not in sc and len(sc["daily_diff"]["strong"]["avg_door_to_ct_min"]) == body["meta"]["days"]
    assert sc["summary"]["strong"]["avg_door_to_ct_min"]["diff_ci95"][1] < 0
    assert body["meta"]["synthetic_profile"] == body["meta"]["synthetic_profile_current"]


def test_benefit_api_reruns_the_study_on_fresh_seeds(api):
    assert api("nurse", "POST", "analytics/benefit/run", json={"days": 10}).status_code == 403  # RBAC
    assert api("analyst", "POST", "analytics/benefit/run", json={"days": 5000}).status_code == 422
    r = api("analyst", "POST", "analytics/benefit/run", json={"days": 6, "first_seed": 5001})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["source"] == "live" and body["meta"]["seeds"] == [5001, 5006]
    assert set(body["scenarios"]) == set(B.SCENARIOS)
    again = api("analyst", "POST", "analytics/benefit/run", json={"days": 6, "first_seed": 5001}).json()
    assert again["scenarios"] == body["scenarios"]  # same seeds, same numbers
