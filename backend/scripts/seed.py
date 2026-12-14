"""Create the schema (SQLite) and load reference data + one synthetic service day.

    python scripts/seed.py                         # normal day, 95 patients, clock at 13:30
    python scripts/seed.py --scenario high_volume  # any scenario from app/simulation/scenarios.py
    python scripts/seed.py --patients 200 --seed 42 --start 08:00

Uses SMARTCT_DATABASE_URL (default sqlite:///./smartct.db). For PostgreSQL run `alembic upgrade head` first.
All data is synthetic and pseudonymised.
"""

from __future__ import annotations

import argparse

import _bootstrap  # noqa: F401


def main() -> None:
    from app.simulation.scenarios import SCENARIOS

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", default="normal", choices=sorted(SCENARIOS))
    ap.add_argument("--patients", type=int, default=None, help="scheduled patients (default: scenario size)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--start", default=None, help="simulated clock after seeding, HH:MM (08:00-19:00)")
    ap.add_argument("--paused", action="store_true", help="leave the simulated clock paused")
    args = ap.parse_args()

    from app.database.base import Base
    from app.database.session import SessionLocal, get_engine
    from app.simulation.scenarios import reset_day, seed_reference

    eng = get_engine()
    if eng.dialect.name == "sqlite":
        Base.metadata.create_all(eng)
    start = None
    if args.start:
        h, m = args.start.split(":")
        start = int(h) * 60 + int(m)
    with SessionLocal() as db:
        seed_reference(db)
        db.commit()
        out = reset_day(db, scenario=args.scenario, seed=args.seed, n_patients=args.patients, start_minute=start,
                        running=False if args.paused else None)
    print(f"seeded {out['patients']} synthetic patients · scenario {out['scenario']} · day {out['service_day']} · "
          f"seed {out['seed']} · clock {int(out['sim_minute']) // 60:02d}:{int(out['sim_minute']) % 60:02d} · "
          f"baseline schedule v{out['baseline_plan_version']}")
    print(f"database: {eng.url.render_as_string(hide_password=True)}")


if __name__ == "__main__":
    main()
