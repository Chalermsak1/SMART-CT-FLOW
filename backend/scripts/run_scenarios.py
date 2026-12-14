"""Run synthetic scenarios end-to-end through the live engine and print operational KPIs.

Each scenario runs in its own throw-away SQLite database: reset → engine advances the simulated clock to the
end of the service day (scripted emergencies, transfers and downtime fire on the way) → KPIs.

Emergency routing and downtime re-plans need a human approval. This script SIMULATES the approver with
`--approve-after N` (approve pending proposals as the synthetic radiologic technologist N simulated minutes
after they are proposed; default 2). Use `--approve-after -1` to leave proposals unapproved.

    python scripts/run_scenarios.py                       # all scenarios
    python scripts/run_scenarios.py normal multi_emergency --until 16:00
"""

from __future__ import annotations

import argparse
import os
import tempfile
import time

import _bootstrap  # noqa: F401


def run_one(name: str, *, until: float, approve_after: float, seed: int | None) -> dict:
    from sqlalchemy import select

    from app.database import session as dbs
    from app.database.base import Base
    from app.models import EmergencyCase, SimState, TransferCase, User
    from app.services.analytics import kpis
    from app.services.clock import SimNow
    from app.services.predictions import accuracy
    from app.simulation.engine import engine
    from app.simulation.scenarios import reset_day, seed_reference

    with tempfile.TemporaryDirectory() as tmp:
        Base.metadata.create_all(dbs.configure_engine(f"sqlite:///{tmp}/scenario.db"))
        t0 = time.perf_counter()
        with dbs.SessionLocal() as db:
            seed_reference(db)
            db.commit()
            out = reset_day(db, scenario=name, seed=seed, running=False)
            approver = db.scalar(select(User).where(User.username == "radtech"))
            approvals = 0
            while True:
                st = db.get(SimState, 1)
                if st.sim_minute >= until:
                    break
                engine.advance(db, min(1.0, until - st.sim_minute), step=0.25, notify_live=False)
                db.flush()
                if approve_after >= 0:
                    approvals += _simulated_approver(db, approver, approve_after, name)
                db.commit()
            st = db.get(SimState, 1)
            now = SimNow(st.service_day, st.sim_minute)
            k = kpis(db, now)
            acc = accuracy(db)
            ems = db.scalars(select(EmergencyCase)).all()
            trs = db.scalars(select(TransferCase)).all()
            for t in trs:
                if t.status != "scanned":
                    print(f"    [{name}] {t.code} not scanned by the end: status {t.status}, exam {t.exam.status if t.exam else '?'}")
            for e in ems:
                if e.status != "completed":
                    print(f"    [{name}] {e.code} not completed: status {e.status}")
            return {
                "scenario": name, "patients": out["patients"], "completed": k["completed"], "avg_wait": k["avg_wait_min"],
                "p90_wait": k["p90_wait_min"], "door_to_ct": k["avg_door_to_ct_min"],
                "util_ct1": k["utilization"].get("CT-1", 0), "util_ct2": k["utilization"].get("CT-2", 0),
                "emergencies": f"{sum(1 for e in ems if e.status == 'completed')}/{len(ems)}",
                "transfers": f"{sum(1 for t in trs if t.status == 'scanned')}/{len(trs)}",
                "approvals": approvals, "secs": time.perf_counter() - t0,
                "cov80": acc.get("coverage_p80"), "cov90": acc.get("coverage_p90"), "n_pred": acc.get("n", 0),
            }


def _simulated_approver(db, approver, approve_after: float, name: str) -> int:  # noqa: ANN001
    """SIMULATED human approver: approves proposals `approve_after` minutes after they appear. When a proposal is
    refused as stale (e.g. a patient started meanwhile) it does what staff would do in the UI: re-preview the
    emergency, or reject the plan and request a fresh re-optimization."""
    from sqlalchemy import select

    from app.core.errors import DomainError
    from app.models import EmergencyCase, SchedulePlan, SimState
    from app.services import emergency as E
    from app.services import schedule as S
    from app.services.clock import SimNow

    st = db.get(SimState, 1)
    now = SimNow(st.service_day, st.sim_minute)
    approved = 0
    for plan in db.scalars(select(SchedulePlan).where(SchedulePlan.status == "proposed")).all():
        if plan.status != "proposed" or now.minute - now.minutes(plan.sim_at) < approve_after:
            continue
        head = S.get_head(db, now.day)
        if plan.based_on_version != head.active_version:
            continue  # will be expired / re-proposed by the next approval
        try:
            with db.begin_nested():
                S.approve(db, plan_id=plan.id, user=approver, expected_version=head.active_version,
                          comment="SIMULATED approver (scripts/run_scenarios.py)", now=now)
            approved += 1
        except DomainError as exc:
            print(f"    [{name}] {now.label} proposal v{plan.version} ({plan.kind}) refused: {exc} → re-planning")
            with db.begin_nested():
                if plan.emergency_case_id:
                    E.preview(db, case=db.get(EmergencyCase, plan.emergency_case_id), user=approver, now=now)
                else:
                    S.reject(db, plan_id=plan.id, user=approver, reason="stale after refusal (simulated approver)", now=now)
                    S.propose(db, user=approver, now=now, kind="reoptimize", reason=f"re-plan after stale v{plan.version}: {plan.reason}"[:200])
    return approved


def main() -> None:
    from app.simulation.scenarios import SCENARIOS

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenarios", nargs="*", metavar="SCENARIO", help=f"default: all ({', '.join(SCENARIOS)})")
    ap.add_argument("--until", default="19:30", help="simulated end time HH:MM (default 19:30)")
    ap.add_argument("--approve-after", type=float, default=2.0, help="simulated approver delay in minutes; -1 = never")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()
    unknown = [n for n in args.scenarios if n not in SCENARIOS]
    if unknown:
        ap.error(f"unknown scenario(s): {', '.join(unknown)}")
    os.environ.setdefault("SMARTCT_ENVIRONMENT", "test")
    h, m = args.until.split(":")
    until = int(h) * 60 + int(m)

    rows = []
    for name in args.scenarios or list(SCENARIOS):
        print(f"running {name} …", flush=True)
        rows.append(run_one(name, until=until, approve_after=args.approve_after, seed=args.seed))
    hdr = f"{'scenario':18s} {'pts':>4s} {'done':>4s} {'wait':>6s} {'p90':>6s} {'d2ct':>6s} {'CT-1':>5s} {'CT-2':>5s} {'emerg':>6s} {'xfer':>5s} {'appr':>4s} {'cov80':>5s} {'cov90':>5s} {'sec':>5s}"
    print("\n" + hdr + "\n" + "-" * len(hdr))
    for r in rows:
        d2ct = f"{r['door_to_ct']:.1f}" if r["door_to_ct"] is not None else "—"
        print(f"{r['scenario']:18s} {r['patients']:4d} {r['completed']:4d} {r['avg_wait']:6.1f} {r['p90_wait']:6.1f} {d2ct:>6s} "
              f"{r['util_ct1']:5.0%} {r['util_ct2']:5.0%} {r['emergencies']:>6s} {r['transfers']:>5s} {r['approvals']:4d} "
              f"{_pct(r['cov80']):>5s} {_pct(r['cov90']):>5s} {r['secs']:5.1f}")
    print("\nwait = ready→room-in minutes (scanned patients); d2ct = emergency door-to-scan; cov80/cov90 = share of "
          "completed scans whose actual room time was within the predicted P80/P90 (nominal 80%/90%); synthetic data only.")


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v:.0%}"


if __name__ == "__main__":
    main()
