"""Benefit evaluation: Smart CT Flow vs a traditional department over many seeded synthetic days, with uncertainty.

Each simulated day is run three times on the identical cohort (common random numbers): the smart policy and two
traditional baselines.

* typical: the traditional policy the Digital Twin uses (15-min slots, static lanes, IV placed in the scanner room,
  emergencies wait 12 min triage + 4 min transport, manual transfer coordination);
* strong: a well-run department without this software, credited with every process change that needs none: IVs in a
  prep bay, an idle room taking waiting patients, pre-alerted emergencies sent straight to CT as fast as smart sends
  them (same decision minute, same transport, briefed team), transfers registered from the referral call, and a hand
  re-plan after a breakdown. What remains is what the software adds; this is the conservative comparison. Typical
  minus strong is what the process changes alone give.

Scenarios: normal day, high volume, CT down (one room out of service for 30-120 min, starting at a random time) and
twice the usual number of emergencies.

Uncertainty reported, per scenario and metric:

* the 95% interval of the mean paired difference (bootstrap over days): how precisely the model pins the average;
* the spread of single days (10th-90th percentile of daily differences): what any one day may look like;
* the share of days on which smart was better, and worse;
* how often the duration and transfer CT-ready P80/P90 predictions held against the simulated truth;
* sensitivity: true durations 10% shorter or 20% longer than the prediction model expects (predictions unchanged).

What it is not: every number is model output on synthetic data. The baselines are models of a traditional department,
not measurements of one. The intervals cover simulation variability only, not how well the model fits a real hospital.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

from app.core.config import get_settings
from app.simulation.des import (
    DELAYED_BY_EMERGENCY_MIN,
    STRONG,
    TYPICAL,
    DesConfig,
    DesResult,
    build_day,
    delayed_by_emergencies,
    prediction_coverage,
    simulate_smart,
    simulate_traditional,
)

STORED = Path(__file__).with_name("benefit_study.json")
BOOTSTRAP_RESAMPLES = 4000
BOOTSTRAP_SEED = 20261215

SCENARIOS: dict[str, dict] = {
    "normal": {"label": "Normal day", "description": "95 scheduled patients, 4 emergencies, about 5% transfers"},
    "high_volume": {"label": "High volume", "description": "120 scheduled patients, 4 emergencies"},
    "ct_down": {"label": "CT down",
                "description": "One room (random) out of service for 30-120 min, starting between 09:00 and 15:00"},
    "multi_emergency": {"label": "Many emergencies", "description": "8 emergencies, twice the usual number"},
}

METRICS: dict[str, dict] = {
    "avg_door_to_ct_min": {"label": "Emergency door-to-CT", "unit": "min", "lower_is_better": True},
    "avg_wait_min": {"label": "Average wait", "unit": "min", "lower_is_better": True},
    "p90_wait_min": {"label": "Long waits (P90)", "unit": "min", "lower_is_better": True},
    "overtime_min": {"label": "Overtime after 20:00", "unit": "min", "lower_is_better": True},
    "transfer_arrival_to_ct_min": {"label": "Transfer arrival-to-CT", "unit": "min", "lower_is_better": True},
    # Who pays for the emergencies: routine patients entering the room more than 5 min later than on the same day and
    # plan replayed without them (des.delayed_by_emergencies).
    "routine_delayed_by_emergencies": {"label": f"Routine patients delayed > {DELAYED_BY_EMERGENCY_MIN:.0f} min by emergencies",
                                       "unit": "patients", "lower_is_better": True},
}

# Prediction-error sensitivity: true durations scaled, the prediction model left as it is.
BIASES: dict[str, dict] = {
    "0.9": {"label": "Durations 10% shorter than predicted", "bias": 0.9},
    "1.2": {"label": "Durations 20% longer than predicted", "bias": 1.2},
}

BASELINES = {"typical": TYPICAL, "strong": STRONG}


def day_config(scenario: str, seed: int, *, bias: float = 1.0) -> DesConfig:
    kw: dict = {}
    if scenario == "high_volume":
        kw["n_patients"] = 120
    elif scenario == "multi_emergency":
        kw["emergencies"] = 8
    elif scenario == "ct_down":
        rng = np.random.default_rng([seed, BOOTSTRAP_SEED])  # its own stream: the cohort is the normal day's
        machine = "CT-1" if rng.random() < 0.5 else "CT-2"
        start = round(float(rng.uniform(9 * 60, 15 * 60)), 1)
        kw["downtime"] = (machine, start, round(start + float(rng.uniform(30, 120)), 1))
    elif scenario != "normal":
        raise KeyError(scenario)
    return DesConfig(seed=seed, duration_bias=bias, **kw)


def _r(v: float | None) -> float | None:
    return None if v is None else round(float(v), 2)


def _metrics(res: DesResult, quiet: DesResult) -> dict:
    return ({k: _r(res.metrics.get(k)) for k in METRICS} | {"unserved": len(res.unserved)}
            | {"routine_delayed_by_emergencies": delayed_by_emergencies(res, quiet)})


def run_day(scenario: str, seed: int, *, bias: float = 1.0) -> dict:
    """One synthetic day, three policies on the same patients. JSON-native, so a stored row compares equal.

    Each policy also replays the day without its emergencies (same patients, same plan) to count the routine patients
    the emergencies pushed back."""
    cfg = day_config(scenario, seed, bias=bias)
    day = build_day(cfg)
    quiet = replace(day, emergencies=[])
    smart = simulate_smart(day)
    return {
        "seed": seed,
        "downtime": list(cfg.downtime) if cfg.downtime else None,
        "smart": _metrics(smart, simulate_smart(quiet)),
        **{name: _metrics(simulate_traditional(day, base), simulate_traditional(quiet, base))
           for name, base in BASELINES.items()},
        "coverage": prediction_coverage(day, smart),
    }


def summarize_metric(baseline: list[float | None], smart: list[float | None], *, lower_is_better: bool) -> dict:
    """Paired comparison over days: mean difference (smart - baseline) with a bootstrap 95% interval."""
    pairs = [(b, s) for b, s in zip(baseline, smart) if b is not None and s is not None]
    n = len(pairs)
    if not n:
        return {"n": 0}
    b = np.array([p[0] for p in pairs])
    s = np.array([p[1] for p in pairs])
    d = s - b
    idx = np.random.default_rng(BOOTSTRAP_SEED).integers(0, n, size=(BOOTSTRAP_RESAMPLES, n))
    boot_d = d[idx].mean(axis=1)
    boot_b = b[idx].mean(axis=1)
    better = d < 0 if lower_is_better else d > 0
    worse = d > 0 if lower_is_better else d < 0
    out = {
        "n": n,
        "baseline_mean": _r(b.mean()), "smart_mean": _r(s.mean()),
        "diff_mean": _r(d.mean()),
        "diff_ci95": [_r(np.percentile(boot_d, 2.5)), _r(np.percentile(boot_d, 97.5))],
        "daily_p10": _r(np.percentile(d, 10)), "daily_p50": _r(np.percentile(d, 50)),
        "daily_p90": _r(np.percentile(d, 90)),
        "better_share": round(float(better.mean()), 3), "worse_share": round(float(worse.mean()), 3),
        "pct_change": None, "pct_ci95": None,
    }
    if b.mean() > 0 and (boot_b > 0).all():
        pct = 100 * boot_d / boot_b
        out["pct_change"] = round(float(100 * d.mean() / b.mean()), 1)
        out["pct_ci95"] = [round(float(np.percentile(pct, 2.5)), 1), round(float(np.percentile(pct, 97.5)), 1)]
    return out


def _coverage(days: list[dict]) -> dict:
    tot = {k: sum(d["coverage"][k] for d in days) for k in days[0]["coverage"]}

    def frac(k: str, n: str) -> float | None:
        return round(tot[k] / tot[n], 3) if tot[n] else None

    return {"duration_n": tot["duration_n"], "duration_p80": frac("duration_p80", "duration_n"),
            "duration_p90": frac("duration_p90", "duration_n"), "eta_n": tot["eta_n"],
            "eta_p80": frac("eta_p80", "eta_n"), "eta_p90": frac("eta_p90", "eta_n")}


def _section(days: list[dict]) -> dict:
    summary = {
        name: {k: summarize_metric([d[name][k] for d in days], [d["smart"][k] for d in days],
                                   lower_is_better=spec["lower_is_better"]) for k, spec in METRICS.items()}
        for name in BASELINES
    }
    return {"summary": summary, "coverage": _coverage(days), "days": days}


def _task(args: tuple[str, int, float]) -> dict:
    scenario, seed, bias = args
    return run_day(scenario, seed, bias=bias)


def default_workers() -> int:
    return max(1, min(4, os.cpu_count() or 1))


def run_study(days: int = 200, first_seed: int = 1, *, workers: int | None = None) -> dict:
    """Simulate `days` seeded days per scenario (and per sensitivity case). workers=0 runs in this process."""
    t0 = time.perf_counter()
    seeds = list(range(first_seed, first_seed + days))
    tasks = [(sc, s, 1.0) for sc in SCENARIOS for s in seeds]
    tasks += [("normal", s, spec["bias"]) for spec in BIASES.values() for s in seeds]
    workers = default_workers() if workers is None else workers
    if workers:
        with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn")) as ex:
            rows = list(ex.map(_task, tasks, chunksize=16))
    else:
        rows = [_task(t) for t in tasks]
    it = iter(rows)
    scenarios = {sc: SCENARIOS[sc] | _section([next(it) for _ in seeds]) for sc in SCENARIOS}
    sensitivity = {key: {"label": spec["label"], "bias": spec["bias"]} | _section([next(it) for _ in seeds])
                   for key, spec in BIASES.items()}
    unserved = sum(d[p]["unserved"] for sec in (*scenarios.values(), *sensitivity.values()) for d in sec["days"]
                   for p in ("smart", *BASELINES))
    return {
        "meta": {
            "days": days, "seeds": [seeds[0], seeds[-1]], "simulated_days": len(tasks),
            "elapsed_s": round(time.perf_counter() - t0, 1), "workers": workers,
            "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED},
            "metrics": METRICS, "baselines": {k: b.describe() for k, b in BASELINES.items()},
            "unserved_total": unserved,
            "synthetic_profile": get_settings().synthetic_profile,
        },
        "scenarios": scenarios,
        "sensitivity": sensitivity,
    }


_POLICIES = ("smart", *BASELINES)


def _columns(days: list[dict]) -> dict:
    """Per-day rows stored column-wise: the same numbers in a quarter of the space."""
    return {"seed": [d["seed"] for d in days], "downtime": [d["downtime"] for d in days],
            **{p: {k: [d[p][k] for d in days] for k in days[0][p]} for p in (*_POLICIES, "coverage")}}


def _rows(cols: dict) -> list[dict]:
    return [{"seed": s, "downtime": cols["downtime"][i],
             **{p: {k: v[i] for k, v in cols[p].items()} for p in _POLICIES},
             "coverage": {k: v[i] for k, v in cols["coverage"].items()}} for i, s in enumerate(cols["seed"])]


def dumps(study: dict) -> str:
    """The study as stored: per-day rows column-wise."""
    def pack(sec: dict) -> dict:
        return {k: v for k, v in sec.items() if k != "days"} | {"day_columns": _columns(sec["days"])}

    out = study | {"scenarios": {k: pack(v) for k, v in study["scenarios"].items()},
                   "sensitivity": {k: pack(v) for k, v in study["sensitivity"].items()}}
    return json.dumps(out, separators=(",", ":")) + "\n"


def loads(text: str) -> dict:
    data = json.loads(text)
    for group in ("scenarios", "sensitivity"):
        for sec in data[group].values():
            sec["days"] = _rows(sec.pop("day_columns"))
    return data


def load_stored() -> dict | None:
    return loads(STORED.read_text()) if STORED.exists() else None


def public_view(study: dict) -> dict:
    """The study without its per-day rows, plus each metric's daily differences for the distribution strip."""

    def view(sec: dict) -> dict:
        daily = {name: {k: [None if d[name][k] is None or d["smart"][k] is None
                            else round(d["smart"][k] - d[name][k], 1) for d in sec["days"]] for k in METRICS}
                 for name in BASELINES}
        return {k: v for k, v in sec.items() if k != "days"} | {"daily_diff": daily}

    return {"meta": study["meta"], "scenarios": {k: view(v) for k, v in study["scenarios"].items()},
            "sensitivity": {k: view(v) for k, v in study["sensitivity"].items()}}
