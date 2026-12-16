"""Machine status changes (downtime / maintenance / restore). Active scans always complete first."""

from __future__ import annotations

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core import catalog as C
from app.core.errors import Conflict, NotFound, StaleSchedule, ValidationFailed
from app.core.timeutil import clock
from app.models import (
    CTMachine,
    EmergencyCase,
    ExaminationOrder,
    MachineCapability,
    OperationalEvent,
    PerformedProcedureStep,
    QueueEntry,
    ScanSession,
    ScheduleAssignment,
    User,
)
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


# --- Adding and removing CT rooms ---------------------------------------------------------------------------------
# What counts as a room having been used: then it is kept (history refers to it) and can only be taken out of service.
ROOM_HISTORY = (
    ("scan sessions", ScanSession.machine_id), ("queue entries", QueueEntry.machine_id),
    ("planned assignments", ScheduleAssignment.machine_id), ("scanner steps", PerformedProcedureStep.machine_id),
    ("examinations", ExaminationOrder.assigned_machine_id), ("emergency routings", EmergencyCase.recommended_machine_id),
)


def _refresh_rooms(db: Session) -> None:
    from app.scheduler.state import (
        machine_specs,  # also brings the prediction models' room table up to date
    )

    machine_specs(db)


def add_room(db: Session, *, room: dict, user: User, now: SimNow) -> CTMachine:
    """A new CT room that works like its lane's reference room (CT-1 fast-track, CT-2 complex): same capabilities,
    speed and local facts, which can be edited afterwards. It is available at once, but the approved plan does not
    use it until a re-optimisation that includes it is approved (meanwhile only idle-room assist sends patients)."""
    if db.get(CTMachine, room["id"]) is not None:
        raise Conflict(f"{room['id']} already exists")
    clash = db.scalars(select(CTMachine).where(CTMachine.ae_title == room["ae_title"])).first()
    if clash is not None:
        raise Conflict(f"AE title {room['ae_title']} is already used by {clash.id}")
    ref = db.get(CTMachine, C.lane_machine(room["lane"]))
    m = CTMachine(id=room["id"], name=room["name"], lane=room["lane"], ae_title=room["ae_title"], status="available",
                  speed_factor=ref.speed_factor, icu_capable=ref.icu_capable, max_weight_kg=ref.max_weight_kg,
                  injector=ref.injector, injector_prime_min=ref.injector_prime_min,
                  transport_from_ed_min=ref.transport_from_ed_min, staff_ready=ref.staff_ready,
                  progress_source="simulation")
    db.add(m)
    db.flush()
    for c in ref.capabilities:
        db.add(MachineCapability(machine_id=m.id, protocol_code=c.protocol_code, supported=c.supported,
                                 contrast_supported=c.contrast_supported, setup_extra_min=c.setup_extra_min,
                                 preferred=c.preferred))
    db.flush()
    log_event(db, day=now.day, sim_at=now.utc, kind="machine.added", category="machine",
              message=f"{m.id} ({m.name}) added by {user.role.replace('_', ' ')}, works like {ref.id}; "
                      "re-optimise and approve to plan patients into it")
    audit(db, user=user, action="machine.add", entity_type="machine", entity_id=m.id,
          detail={"lane": m.lane, "ae_title": m.ae_title, "like": ref.id})
    emit(db, {"type": "machine.added", "data": {"id": m.id}})
    _refresh_rooms(db)
    db.refresh(m)
    return m


def remove_room(db: Session, *, machine_id: str, user: User, now: SimNow) -> None:
    """Remove a room the department added that was never used. CT-1 and CT-2, and any room that history refers to,
    are kept: take them out of service instead (machine status)."""
    m = db.get(CTMachine, machine_id)
    if m is None:
        raise NotFound(f"machine {machine_id} not found")
    if machine_id in C.REFERENCE_ROOMS:
        raise Conflict(f"{machine_id} is a reference room and is never removed; take it out of service instead")
    used = {label: n for label, col in ROOM_HISTORY
            if (n := db.scalar(select(func.count()).where(col == machine_id)))}
    if used:
        raise Conflict(f"{machine_id} has history ({', '.join(f'{n} {k}' for k, n in used.items())}); "
                       "take it out of service instead", details={"history": used})
    # event-log lines about the room itself (added, settings) stay, detached from the removed row
    db.execute(update(OperationalEvent).where(OperationalEvent.machine_id == machine_id).values(machine_id=None))
    db.delete(m)
    db.flush()
    log_event(db, day=now.day, sim_at=now.utc, kind="machine.removed", category="machine",
              message=f"{machine_id} removed by {user.role.replace('_', ' ')} (never used)")
    audit(db, user=user, action="machine.remove", entity_type="machine", entity_id=machine_id)
    emit(db, {"type": "machine.removed", "data": {"id": machine_id}})
    _refresh_rooms(db)
