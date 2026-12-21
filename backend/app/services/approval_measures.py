"""A-06: what happens to proposals and how long emergency routings wait for a decision, for today's service day.

Counts and minutes only, no patient identifiers. A *quick* approval (within QUICK_SECONDS of the proposal, on the wall
clock) is a prompt to look at how proposals are checked, not proof that one was not: H-18.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.timeutil import ensure_utc
from app.models import EmergencyCase, OperationalEvent, ScheduleApproval, SchedulePlan
from app.services import department as D
from app.services.clock import SimNow
from app.services.referral_measures import stat

QUICK_SECONDS = 10
OUTCOMES = ("approved", "rejected", "rolled_back", "expired", "waiting")
DECISIONS = ("approved", "rejected", "rolled_back")


@dataclass(frozen=True)
class PlanRow:
    kind: str
    outcome: str  # approved | rejected | rolled_back | expired | waiting
    decision_min: float | None  # department minutes from the proposal to its decision
    override: bool = False  # staff forced a room other than the software's pick
    waited_min: float | None = None  # emergency routing: how long it had waited when decided
    decided_role: str | None = None
    quick: bool = False  # approved within QUICK_SECONDS of being proposed (wall clock)


@dataclass
class Rows:
    escalate_min: int
    plans: list[PlanRow] = field(default_factory=list)
    waiting_now: list[float] = field(default_factory=list)  # emergency routings waiting now: minutes so far
    escalations: int = 0


def compute(rows: Rows) -> dict:
    by_kind: dict[str, dict] = {}
    for kind in sorted({p.kind for p in rows.plans}):
        mine = [p for p in rows.plans if p.kind == kind]
        n = Counter(p.outcome for p in mine)
        by_kind[kind] = {"proposed": len(mine), **{o: n.get(o, 0) for o in OUTCOMES},
                         "decision": stat([p.decision_min for p in mine if p.outcome in DECISIONS])}
    waits = [p.waited_min for p in rows.plans if p.waited_min is not None]
    roles: dict[str, dict] = {}
    for p in rows.plans:
        if p.decided_role and p.outcome in DECISIONS:
            roles.setdefault(p.decided_role, dict.fromkeys(DECISIONS, 0))[p.outcome] += 1
    approved = [p for p in rows.plans if p.outcome == "approved"]
    return {
        "by_kind": by_kind,
        "emergency_wait": {**stat(waits), "max_min": round(max(waits), 1) if waits else None,
                           "over_limit": sum(1 for w in waits if w >= rows.escalate_min - 1e-6),
                           "limit_min": rows.escalate_min},
        "waiting_now": {"n": len(rows.waiting_now),
                        "longest_min": round(max(rows.waiting_now), 1) if rows.waiting_now else None},
        "escalations": rows.escalations,
        "overrides": {"proposed": sum(1 for p in rows.plans if p.override),
                      "approved": sum(1 for p in approved if p.override)},
        "decisions_by_role": roles,
        "quick_approvals": {"approved": len(approved), "quick": sum(1 for p in approved if p.quick),
                            "within_seconds": QUICK_SECONDS},
    }


def gather(db: Session, now: SimNow) -> Rows:
    m = now.minutes
    rows = Rows(escalate_min=D.escalate_min(D.get(db)))
    plans = db.scalars(select(SchedulePlan).where(SchedulePlan.service_day == now.day).order_by(SchedulePlan.id)).all()
    first: dict[int, ScheduleApproval] = {}
    if plans:
        for d in db.scalars(select(ScheduleApproval).where(ScheduleApproval.plan_id.in_([p.id for p in plans]))
                            .order_by(ScheduleApproval.id)).all():
            first.setdefault(d.plan_id, d)
    for p in plans:
        d = first.get(p.id)
        if d is not None:
            outcome = d.decision
        elif p.status in ("proposed", "expired"):
            outcome = "waiting" if p.status == "proposed" else "expired"
        else:
            continue
        quick = bool(d is not None and d.decision == "approved" and d.decided_at and p.created_at
                     and (ensure_utc(d.decided_at) - ensure_utc(p.created_at)).total_seconds() < QUICK_SECONDS)
        rows.plans.append(PlanRow(p.kind, outcome, round(m(d.sim_at) - m(p.sim_at), 2) if d is not None and d.sim_at else None,
                                  override=bool((p.solver or {}).get("override")), waited_min=d.waited_min if d else None,
                                  decided_role=d.decided_role if d else None, quick=quick))
    for c in db.scalars(select(EmergencyCase).where(EmergencyCase.status == "proposed",
                                                    EmergencyCase.awaiting_since.is_not(None))).all():
        rows.waiting_now.append(now.minute - m(c.awaiting_since))
    rows.escalations = len(db.scalars(select(OperationalEvent.id).where(
        OperationalEvent.service_day == now.day, OperationalEvent.kind == "emergency.approval_overdue")).all())
    return rows


def approval_measures(db: Session, now: SimNow) -> dict:
    return {"service_day": now.day.isoformat(), **compute(gather(db, now))}
