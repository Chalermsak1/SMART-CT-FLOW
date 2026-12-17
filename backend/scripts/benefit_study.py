"""Measure Smart CT Flow's benefit over many seeded synthetic days, with uncertainty (see app/simulation/benefit.py).

Every day is simulated with the smart policy and two traditional baselines on the same patients, for four scenarios
(normal, high volume, CT down, many emergencies) plus a prediction-error sensitivity check. The result is written
to app/simulation/benefit_study.json, which the API serves (GET /api/v1/analytics/benefit) and a test re-checks
against the code (test_stored_study_matches_the_current_code). Re-run it after changing the simulation or planner.

    python scripts/benefit_study.py                 # 200 days per scenario, writes the stored study
    python scripts/benefit_study.py --days 50 --first-seed 1001 --no-write   # a fresh look, prints only
    python scripts/benefit_study.py --fit-calibration   # refit the simulation's duration calibration (seeds 1001-1030)
"""

from __future__ import annotations

import argparse
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import _bootstrap  # noqa: F401


def _r(v: float, d: int = 1) -> str:
    """Round like the UI (JavaScript toFixed: the exact binary value, halves away from zero) so both show one number."""
    return str(Decimal(v).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP))


def _fmt(v: float | None, unit: str = "", d: int = 1) -> str:
    return "n/a" if v is None else ("+" if v > 0 else "") + _r(v, d) + unit


def markdown(study: dict) -> str:
    from app.simulation.benefit import METRICS

    m = study["meta"]
    out = [(f"Benefit study: {m['days']} synthetic days per scenario (seeds {m['seeds'][0]}-{m['seeds'][1]}), "
            f"{m['simulated_days']} simulated days, {m['elapsed_s']} s. Smart minus traditional; negative is better."), ""]

    def table(sec: dict, base: str) -> list[str]:
        rows = ["| Metric | Traditional | Smart | Difference (95% CI) | Change (95% CI) | Smart better | Single days P10 to P90 |",
                "|---|---|---|---|---|---|---|"]
        for k, spec in METRICS.items():
            s = sec["summary"][base][k]
            if not s.get("n"):
                rows.append(f"| {spec['label']} | n/a | n/a | n/a | n/a | n/a | n/a |")
                continue
            lo, hi = s["diff_ci95"]
            pct = "n/a" if s["pct_change"] is None else \
                f"{_fmt(s['pct_change'], '%', 0)} ({_fmt(s['pct_ci95'][0], '', 0)} to {_fmt(s['pct_ci95'][1], '', 0)})"
            rows.append(f"| {spec['label']} | {_r(s['baseline_mean'])} | {_r(s['smart_mean'])} | "
                        f"{_fmt(s['diff_mean'])} ({_fmt(lo)} to {_fmt(hi)}) | {pct} | {_r(100 * s['better_share'], 0)}% of "
                        f"{s['n']} days | {_fmt(s['daily_p10'])} to {_fmt(s['daily_p90'])} |")
        return rows

    def split(sec: dict) -> list[str]:
        """Typical -> strong is what process changes alone give; strong -> smart is what the software adds on top."""
        rows = ["| Metric | Typical | Process changes, no software | The software on top (95% CI) | Smart |",
                "|---|---|---|---|---|"]
        for k, spec in METRICS.items():
            t, s = sec["summary"]["typical"][k], sec["summary"]["strong"][k]
            if not t.get("n") or not s.get("n"):
                continue
            rows.append(f"| {spec['label']} | {_r(t['baseline_mean'])} | {_fmt(s['baseline_mean'] - t['baseline_mean'])} | "
                        f"{_fmt(s['diff_mean'])} ({_fmt(s['diff_ci95'][0])} to {_fmt(s['diff_ci95'][1])}) | "
                        f"{_r(s['smart_mean'])} |")
        return rows

    for sec in study["scenarios"].values():
        c = sec["coverage"]
        out += [f"## {sec['label']}: {sec['description']}", ""]
        for base, title in (("strong", "vs strong traditional department (conservative)"),
                            ("typical", "vs typical traditional department")):
            out += [f"**{title}**", "", *table(sec, base), ""]
        out += ["**Where the gain over a typical department comes from**", "", *split(sec), ""]
        eta = "" if not c["eta_n"] else \
            f"; transfer CT-ready P80 held {_r(100 * c['eta_p80'], 0)}%, P90 {_r(100 * c['eta_p90'], 0)}% of {c['eta_n']}"
        out += [(f"Predictions: duration P80 held {_r(100 * c['duration_p80'], 0)}%, P90 {_r(100 * c['duration_p90'], 0)}% "
                 f"of {c['duration_n']} exams{eta}."), ""]
    out += ["## Sensitivity: true durations differ from the predictions (normal day, vs strong baseline)", ""]
    for sec in study["sensitivity"].values():
        out += [f"**{sec['label']}**", "", *table(sec, "strong"), ""]
    out.append(f"Unserved patients across every simulated day and policy: {m['unserved_total']}.")
    return "\n".join(out)


def main() -> None:
    from app.simulation.benefit import STORED, dumps, run_study

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=200)
    ap.add_argument("--first-seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=None, help="processes (default: up to 4); 0 = this process")
    ap.add_argument("--out", type=Path, default=STORED)
    ap.add_argument("--no-write", action="store_true", help="print the summary only")
    ap.add_argument("--fit-calibration", action="store_true",
                    help="refit and store the duration calibration the simulation predicts with, then stop "
                         "(re-run the study afterwards)")
    args = ap.parse_args()
    if args.fit_calibration:
        import json

        from app.simulation.des import CALIBRATION_FILE, fit_calibration

        cal = fit_calibration()
        CALIBRATION_FILE.write_text(json.dumps(cal, indent=1) + "\n")
        print(f"wrote {CALIBRATION_FILE}: {json.dumps(cal)}")
        return
    study = run_study(days=args.days, first_seed=args.first_seed, workers=args.workers)
    print(markdown(study))
    if not args.no_write:
        args.out.write_text(dumps(study))
        print(f"\nwrote {args.out} ({args.out.stat().st_size // 1024} KiB)")


if __name__ == "__main__":
    main()
