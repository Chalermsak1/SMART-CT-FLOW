"""What does a pre-alert change in the live simulation? Paired runs of the same patient on the same seeded day.

For each seed the same synthetic day is run three times, each in its own throw-away SQLite database:

  prealert   a suspected stroke is announced by the ambulance crew ETA minutes ahead; nothing of CT readiness is
             known (IV line and contrast screen are ED work after arrival); approved at once.
  reported   the same pre-alert, but the crew reports the IV line placed and the screen done while on the way.
  at_door    the same patient arrives unannounced at the minute the pre-alerted patient actually arrived (the
             simulation draws an ETA error), with the same readiness as `prealert`; approved at once.

Approvals are immediate in every arm (a real approver adds the same minute or two to each). The emergency's own
scan, positioning and prep durations are the same draw in all three arms (seeded by its examination id, which is
checked). Measured: door-to-CT from the actual arrival, and the minutes the chosen room stood empty before the
patient's room-in (what holding the room costs the routine queue).

    python scripts/prealert_effect.py --seeds 20 --eta 15

Room-hold rule: a routine patient may start in a room held for a pre-alerted emergency only if its predicted
occupancy ends before the emergency is expected to be ready. ``--hold p90`` judges that by the routine patient's
P90 instead of its P50 (the rule in use). Compare the two on identical plans with SMARTCT_OPTIMIZER_DETERMINISTIC=true:

    SMARTCT_OPTIMIZER_DETERMINISTIC=true python scripts/prealert_effect.py --seeds 30 --eta 15 --hold p50
    SMARTCT_OPTIMIZER_DETERMINISTIC=true python scripts/prealert_effect.py --seeds 30 --eta 15 --hold p90
"""

from __future__ import annotations

import argparse
import os
import statistics
import tempfile

import _bootstrap  # noqa: F401

os.environ.setdefault("SMARTCT_OPTIMIZER_TIME_LIMIT_S", "1.5")
os.environ.setdefault("SMARTCT_SIM_AUTOSTART", "false")
os.environ.setdefault("SMARTCT_SEED_ON_STARTUP", "false")


def _run(seed: int, alert_at: float, arm: str, eta: float, arrival: float | None) -> dict:
    from sqlalchemy import select

    from app.database import session as dbs
    from app.database.base import Base
    from app.models import EmergencyCase, ExaminationOrder, User
    from app.services import emergency as E
    from app.services import schedule as S
    from app.services.clock import SimNow
    from app.simulation.engine import engine
    from app.simulation.scenarios import reset_day, seed_reference

    with tempfile.TemporaryDirectory() as tmp:
        Base.metadata.create_all(dbs.configure_engine(f"sqlite:///{tmp}/run.db"))
        with dbs.SessionLocal() as db:
            seed_reference(db)
            db.commit()
            reset_day(db, scenario="normal", seed=seed, start_minute=alert_at if arm != "at_door" else arrival,
                      running=False)
            db.commit()
            er = db.scalars(select(User).where(User.username == "er.staff")).one()
            radtech = db.scalars(select(User).where(User.username == "radtech")).one()
            from app.services.clock import sim_now

            now = sim_now(db)
            ready = {"iv_in_situ": arm == "reported", "contrast_screened": arm == "reported", "egfr_available": False}
            if arm == "at_door":
                case, plan = E.create_emergency(db, user=er, emergency_type="stroke", now=now, **ready)
            else:
                case, plan = E.create_emergency(db, user=er, emergency_type="stroke", now=now, eta_min=eta,
                                                source="ems", **ready)
            S.approve(db, plan_id=plan.id, user=radtech, expected_version=None, now=now, comment="prealert_effect")
            db.commit()
            for _ in range(24):
                engine.advance(db, 5)
                db.commit()
                db.expire_all()
                c = db.get(EmergencyCase, case.id)
                if c.actual_door_to_ct is not None:
                    break
            c = db.get(EmergencyCase, case.id)
            ex = c.exam
            n = SimNow(now.day, 0)
            room_in = n.minutes(ex.room_in_at)
            # how long the room stood empty between the previous patient leaving and this room-in
            prev = db.scalars(select(ExaminationOrder).where(
                ExaminationOrder.assigned_machine_id == ex.assigned_machine_id,
                ExaminationOrder.room_out_at.is_not(None), ExaminationOrder.room_out_at <= ex.room_in_at)
                .order_by(ExaminationOrder.room_out_at.desc()).limit(1)).first()
            idle = room_in - n.minutes(prev.room_out_at) if prev is not None else None
            return {"arm": arm, "exam_id": ex.id, "arrived": n.minutes(ex.arrived_at), "d2ct": c.actual_door_to_ct,
                    "machine": ex.assigned_machine_id, "idle_before": idle}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--eta", type=float, default=15.0)
    ap.add_argument("--hold", choices=("p50", "p90"), default="p50",
                    help="routine patient's quantile the room hold checks against (p50 is the rule in use)")
    args = ap.parse_args()
    from app.simulation import engine as engine_module

    engine_module.HOLD_QUANTILE = args.hold
    rows = []
    for seed in range(1, args.seeds + 1):
        alert_at = 9 * 60 + (seed * 47) % (8 * 60)  # alerts spread over 09:00–17:00
        pre = _run(seed, alert_at, "prealert", args.eta, None)
        rep = _run(seed, alert_at, "reported", args.eta, None)
        door = _run(seed, alert_at, "at_door", args.eta, pre["arrived"])
        same = pre["exam_id"] == door["exam_id"] == rep["exam_id"]
        rows.append((seed, alert_at, pre, rep, door, same))
        print(f"seed {seed:>3} alert {int(alert_at) // 60:02d}:{int(alert_at) % 60:02d}  "
              f"at door {door['d2ct']:5.1f}  pre-alert {pre['d2ct']:5.1f}  +reported {rep['d2ct']:5.1f}  "
              f"room idle before {pre['idle_before'] or 0:4.1f} / {door['idle_before'] or 0:4.1f}  "
              f"{'' if same else '(different exam ids!)'}", flush=True)
    paired = [r for r in rows if r[5]]
    diff_pre = [r[2]["d2ct"] - r[4]["d2ct"] for r in paired]
    diff_rep = [r[3]["d2ct"] - r[4]["d2ct"] for r in paired]
    med = statistics.median
    print(f"\n{len(paired)} paired days (ETA {args.eta:.0f} min)")
    print(f"door-to-CT median: at door {med(r[4]['d2ct'] for r in paired):.1f}, pre-alert {med(r[2]['d2ct'] for r in paired):.1f}, "
          f"pre-alert + readiness reported {med(r[3]['d2ct'] for r in paired):.1f} min")
    print(f"pre-alert − at door: median {med(diff_pre):+.1f} min, better on {sum(d < 0 for d in diff_pre)}/{len(paired)} days")
    print(f"reported − at door:  median {med(diff_rep):+.1f} min, better on {sum(d < 0 for d in diff_rep)}/{len(paired)} days")
    print(f"door-to-CT ≤ 25 min: at door {sum(r[4]['d2ct'] <= 25 for r in paired)}, pre-alert {sum(r[2]['d2ct'] <= 25 for r in paired)}, "
          f"reported {sum(r[3]['d2ct'] <= 25 for r in paired)} of {len(paired)}")


if __name__ == "__main__":
    main()
