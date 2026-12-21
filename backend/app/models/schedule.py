"""Immutable schedule versions, assignments and approvals.

A plan's content (its assignments, kind, parent, solver output) can never be
updated or deleted. Only its lifecycle status moves forward:
proposed -> active -> superseded, or proposed -> rejected | expired.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Date, Float, ForeignKey, Index, Integer, String, UniqueConstraint, event, inspect,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.core.timeutil import utcnow
from app.database.base import Base, UTCDateTime

PLAN_KINDS = ("baseline", "emergency", "reoptimize", "transfer", "downtime", "batching", "rollback")
PLAN_STATUSES = ("proposed", "active", "superseded", "rejected", "expired")
_ALLOWED_TRANSITIONS = {
    "proposed": {"active", "rejected", "expired"},
    "active": {"superseded"},
}


class ScheduleHead(Base):
    """Pointer to the active plan of a service day. Optimistic concurrency via row_version."""

    __tablename__ = "schedule_heads"

    service_day: Mapped[date] = mapped_column(Date, primary_key=True)
    active_plan_id: Mapped[int | None] = mapped_column(ForeignKey("schedule_plans.id", use_alter=True))
    active_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    __mapper_args__ = {"version_id_col": row_version}


class SchedulePlan(Base):
    __tablename__ = "schedule_plans"
    __table_args__ = (
        UniqueConstraint("service_day", "version"),
        CheckConstraint("kind in (" + ", ".join(repr(k) for k in PLAN_KINDS) + ")", name="kind"),
        CheckConstraint("status in (" + ", ".join(repr(k) for k in PLAN_STATUSES) + ")", name="status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_plan_id: Mapped[int | None] = mapped_column(ForeignKey("schedule_plans.id"))
    based_on_version: Mapped[int | None] = mapped_column(Integer)
    rollback_of_plan_id: Mapped[int | None] = mapped_column(ForeignKey("schedule_plans.id"))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="proposed")
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    emergency_case_id: Mapped[int | None] = mapped_column(ForeignKey("emergency_cases.id", use_alter=True))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    sim_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    solver: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    metrics: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    changes: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    assignments: Mapped[list[ScheduleAssignment]] = relationship(
        back_populates="plan", order_by="(ScheduleAssignment.machine_id, ScheduleAssignment.sequence)")
    approvals: Mapped[list[ScheduleApproval]] = relationship(back_populates="plan")


class ScheduleAssignment(Base):
    __tablename__ = "schedule_assignments"
    __table_args__ = (
        UniqueConstraint("plan_id", "exam_id"),
        Index("ix_assign_plan_machine_seq", "plan_id", "machine_id", "sequence"),
        CheckConstraint("planned_end_at >= planned_start_at", name="window"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("schedule_plans.id"), nullable=False)
    exam_id: Mapped[int] = mapped_column(ForeignKey("examination_orders.id"), nullable=False)
    machine_id: Mapped[str] = mapped_column(ForeignKey("ct_machines.id"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    planned_start_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    planned_end_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    planned_room_min: Mapped[float] = mapped_column(Float, nullable=False)
    p50: Mapped[float] = mapped_column(Float, nullable=False)
    p90: Mapped[float] = mapped_column(Float, nullable=False)
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_emergency: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    moved_machine: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    shift_min: Mapped[float | None] = mapped_column(Float)

    plan: Mapped[SchedulePlan] = relationship(back_populates="assignments")


class ScheduleApproval(Base):
    __tablename__ = "schedule_approvals"
    __table_args__ = (CheckConstraint("decision in ('approved','rejected','rolled_back')", name="decision"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("schedule_plans.id"), nullable=False, index=True)
    decision: Mapped[str] = mapped_column(String(12), nullable=False)
    decided_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    decided_role: Mapped[str] = mapped_column(String(40), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    sim_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    expected_version: Mapped[int | None] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(String(300))
    idempotency_key: Mapped[str | None] = mapped_column(String(80))
    # For an emergency routing: department minutes from the start of its wait for approval to this decision (A-06).
    waited_min: Mapped[float | None] = mapped_column(Float)

    plan: Mapped[SchedulePlan] = relationship(back_populates="approvals")


class ImmutableScheduleError(RuntimeError):
    pass


@event.listens_for(ScheduleAssignment, "before_update")
def _no_assignment_update(_mapper, _conn, target):  # noqa: ANN001
    raise ImmutableScheduleError(f"schedule assignment {target.id} is immutable")


@event.listens_for(ScheduleAssignment, "before_delete")
def _no_assignment_delete(_mapper, _conn, target):  # noqa: ANN001
    raise ImmutableScheduleError(f"schedule assignment {target.id} is immutable")


@event.listens_for(SchedulePlan, "before_delete")
def _no_plan_delete(_mapper, _conn, target):  # noqa: ANN001
    raise ImmutableScheduleError(f"schedule plan v{target.version} is immutable")


@event.listens_for(SchedulePlan, "before_update")
def _plan_lifecycle_only(_mapper, _conn, target):  # noqa: ANN001
    state = inspect(target)
    for attr in state.attrs:
        hist = attr.history
        if not hist.has_changes():
            continue
        if attr.key == "decided_at":
            continue
        if attr.key == "status":
            old = hist.deleted[0] if hist.deleted else None
            new = hist.added[0] if hist.added else None
            if new not in _ALLOWED_TRANSITIONS.get(old, set()):
                raise ImmutableScheduleError(f"illegal plan status transition {old} -> {new}")
            continue
        raise ImmutableScheduleError(f"schedule plan field '{attr.key}' is immutable")


_PLAN_MUTABLE = {"status", "decided_at"}
_PLAN_TRANSITIONS = {"proposed": {"active", "rejected", "expired"}, "active": {"superseded"}}


@event.listens_for(SchedulePlan, "before_update")
def _plan_content_immutable(_mapper, _conn, target):  # noqa: ANN001
    """A plan's content is frozen at creation; only its lifecycle status may advance (forward only)."""
    from sqlalchemy import inspect as sa_inspect

    state = sa_inspect(target)
    for attr in state.attrs:
        hist = attr.history
        if not hist.has_changes() or attr.key in ("assignments", "approvals"):
            continue
        if attr.key not in _PLAN_MUTABLE:
            raise ImmutableScheduleError(f"schedule plan v{target.version}: '{attr.key}' is immutable")
        if attr.key == "status" and hist.deleted:
            old, new = hist.deleted[0], target.status
            if old != new and new not in _PLAN_TRANSITIONS.get(old, set()):
                raise ImmutableScheduleError(f"schedule plan v{target.version}: illegal transition {old} -> {new}")


@event.listens_for(Session, "before_flush")
def _no_schedule_deletes(session, _ctx, _instances):  # noqa: ANN001
    """Reject deletes of versioned schedule rows before any SQL is emitted (covers relationship cascades)."""
    for obj in session.deleted:
        if isinstance(obj, (SchedulePlan, ScheduleAssignment, ScheduleApproval)):
            raise ImmutableScheduleError(f"{type(obj).__name__} {obj.id} is immutable and cannot be deleted")
