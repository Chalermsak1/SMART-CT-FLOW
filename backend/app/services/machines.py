"""Machine status changes (downtime / maintenance / restore). Active scans always complete first."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFound, StaleSchedule, ValidationFailed
from app.core.timeutil import clock
from app.models import CTMachine, ScanSession, User
from app.services.audit import audit
from app.services.clock import SimNow
from app.services.events import emit, log_event
from app.services.notifications import notify


def set_status(db: Session, *, machine_id: str, status: str, reason: str | None, expected_minutes: float | None,
               user: User | None, now: SimNow, expected_row_version: int | None = None, propose_plan: bool = True):  # noqa: ANN201
    from app.services.schedule import propose

    m = db.get(CTMachine, machine_id)
    if m is None:
        raise NotFound(f"machine {machine_id} not found")
    if status not in ("available", "down", "maintenance"):
        raise ValidationFailed("status must be available, down or maintenance")
    if expected_row_version is not None and expected_row_version != m.row_version:
        raise StaleSchedule(f"{machine_id} was modified concurrently (version {m.row_version})")
    if status == m.status:
        return m, None
    active = db.scalars(select(ScanSession).where(ScanSession.machine_id == machine_id,
                                                  ScanSession.status == "active")).first()
    plan = None
    if status in ("down", "maintenance"):
        if not reason:
            raise ValidationFailed("a reason is required for downtime")
        minutes = expected_minutes if expected_minutes and expected_minutes > 0 else 60.0
        m.status, m.down_reason = status, reason
        m.down_since, m.down_until = now.utc, now.at(now.minute + minutes)
        note = " Active scan will complete first (never interrupted)." if active else ""
        notify(db, kind="machine.downtime", audience="staff", severity="critical",
               title=f"{machine_id} {status} until ~{clock(now.minute + minutes)}",
               body=f"{reason}.{note} Re-optimised schedule proposed for approval.",
               dedup_key=f"machine-down:{machine_id}:{int(now.minute)}", sim_at=now.utc)
        log_event(db, day=now.day, sim_at=now.utc, kind="machine.down", category="machine", machine_id=machine_id,
                  message=f"{machine_id} {status}: {reason} (expected {minutes:.0f} min).{note}")
        db.flush()
        if propose_plan:
            plan = propose(db, user=user, now=now, kind="downtime",
                           reason=f"{machine_id} {status} ({reason}) — move unstarted patients")
    else:
        m.status, m.down_reason, m.down_since, m.down_until = "available", None, None, None
        notify(db, kind="machine.restored", audience="staff", severity="info", title=f"{machine_id} back in service",
               body="Room available again. Request a re-optimisation to rebalance the queue.",
               dedup_key=f"machine-up:{machine_id}:{int(now.minute)}", sim_at=now.utc)
        log_event(db, day=now.day, sim_at=now.utc, kind="machine.restored", category="machine", machine_id=machine_id,
                  message=f"{machine_id} restored to service")
        db.flush()
        if propose_plan:
            plan = propose(db, user=user, now=now, kind="reoptimize", reason=f"{machine_id} restored — rebalance lanes")
    if user is not None:
        audit(db, user=user, action="machine.status", entity_type="machine", entity_id=machine_id,
              detail={"status": status, "reason": reason, "expected_minutes": expected_minutes})
    emit(db, {"type": "machine.status", "data": {"id": machine_id, "status": m.status, "down_reason": m.down_reason}})
    return m, plan


ROOM_SETTINGS = ("transport_from_ed_min", "staff_ready", "injector_prime_min", "max_weight_kg", "icu_capable")
ROOM_LABEL = {"transport_from_ed_min": "ED transport (min)", "staff_ready": "staff on site",
              "injector_prime_min": "injector priming (min)", "max_weight_kg": "weight limit (kg)",
              "icu_capable": "ICU-capable"}


def update_settings(db: Session, *, machine_id: str, changes: dict, expected_row_version: int, user: User,
                    now: SimNow) -> CTMachine:
    """Change a room's local facts (versioned, audited). Routing and planning read them from the next analysis on;
    the active schedule is not changed (re-optimise to apply them to it)."""
    m = db.get(CTMachine, machine_id)
    if m is None:
        raise NotFound(f"machine {machine_id} not found")
    if expected_row_version != m.row_version:
        raise StaleSchedule(f"{machine_id} was modified concurrently (version {m.row_version}); reload and retry")
    diff = {k: (getattr(m, k), v) for k, v in changes.items() if k in ROOM_SETTINGS and v is not None
            and getattr(m, k) != v}
    if not diff:
        return m
    for k, (_, v) in diff.items():
        setattr(m, k, v)
    m.row_version += 1
    summary = ", ".join(f"{ROOM_LABEL[k]} {old} → {new}" for k, (old, new) in diff.items())
    log_event(db, day=now.day, sim_at=now.utc, kind="machine.settings", category="machine", machine_id=m.id,
              message=f"{m.id} settings changed by {user.role.replace('_', ' ')}: {summary}")
    audit(db, user=user, action="machine.settings", entity_type="machine", entity_id=m.id,
          detail={k: {"from": old, "to": new} for k, (old, new) in diff.items()})
    db.flush()
    return m
