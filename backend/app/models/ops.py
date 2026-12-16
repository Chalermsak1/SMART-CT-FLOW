"""Notifications, operational events, audit trail, shadow results, idempotency, simulation state."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Date, Float, ForeignKey, Index, Integer, String, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import utcnow
from app.database.base import Base, UTCDateTime

AUDIENCES = ("staff", "opd", "ipd", "transfer", "er")


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint("audience in (" + ", ".join(repr(a) for a in AUDIENCES) + ")", name="audience"),
        CheckConstraint("severity in ('info','warning','critical')", name="severity"),
        CheckConstraint("status in ('queued','delivered','retrying','undelivered')", name="status"),
        Index("ix_notif_dedup", "dedup_key", "created_at"),
        Index("ix_notif_audience_read", "audience", "read_at"),
        Index("ix_notif_status_next", "status", "next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    audience: Mapped[str] = mapped_column(String(12), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False, default="info")
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(String(500), nullable=False)
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id", ondelete="SET NULL"))
    exam_id: Mapped[int | None] = mapped_column(ForeignKey("examination_orders.id", ondelete="SET NULL"))
    transfer_id: Mapped[int | None] = mapped_column(ForeignKey("transfer_cases.id", ondelete="SET NULL"))
    dedup_key: Mapped[str] = mapped_column(String(160), nullable=False)
    occurrences: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(String(200))
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    read_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    sim_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class OperationalEvent(Base):
    __tablename__ = "operational_events"
    __table_args__ = (
        CheckConstraint(
            "category in ('queue','emergency','transfer','machine','schedule','prep','notification','system')",
            name="category"),
        Index("ix_opevent_day_sim", "service_day", "sim_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_day: Mapped[date] = mapped_column(Date, nullable=False)
    sim_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    category: Mapped[str] = mapped_column(String(12), nullable=False)
    machine_id: Mapped[str | None] = mapped_column(ForeignKey("ct_machines.id"))
    exam_id: Mapped[int | None] = mapped_column(ForeignKey("examination_orders.id", ondelete="SET NULL"))
    message: Mapped[str] = mapped_column(String(300), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_entity", "entity_type", "entity_id"),
        CheckConstraint("outcome in ('success','denied','error')", name="outcome"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    username: Mapped[str | None] = mapped_column(String(64))
    role: Mapped[str | None] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(40))
    detail: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    ip: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str | None] = mapped_column(String(80))
    outcome: Mapped[str] = mapped_column(String(8), nullable=False, default="success")


class ShadowResult(Base):
    """Output of a Shadow Mode run. `committed` is constrained to false: shadow output is never operational."""

    __tablename__ = "shadow_results"
    __table_args__ = (
        CheckConstraint("committed = false", name="never_committed"),
        CheckConstraint("mode in ('live_snapshot','day_replay')", name="mode"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    service_day: Mapped[date] = mapped_column(Date, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    strategy: Mapped[str] = mapped_column(String(32), nullable=False)
    base_plan_id: Mapped[int | None] = mapped_column(ForeignKey("schedule_plans.id"))
    sim_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    operational_metrics: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    shadow_metrics: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    comparison: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    alternative_schedule: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    events_replayed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    solver: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    committed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (UniqueConstraint("key", "user_id", "scope"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    scope: Mapped[str] = mapped_column(String(80), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class SimState(Base):
    """Single-row simulated clock for the synthetic operational day."""

    __tablename__ = "sim_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    service_day: Mapped[date] = mapped_column(Date, nullable=False)
    sim_minute: Mapped[float] = mapped_column(Float, nullable=False)
    speed: Mapped[float] = mapped_column(Float, nullable=False, default=10.0)
    running: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scenario: Mapped[str] = mapped_column(String(32), nullable=False, default="normal")
    seed: Mapped[int] = mapped_column(Integer, nullable=False, default=9520)
    n_patients: Mapped[int] = mapped_column(Integer, nullable=False, default=95)
    lane_assist: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    script: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    counters: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class DepartmentSettings(Base):
    """Single-row settings a department adjusts to fit its own practice (hours, emergency targets)."""

    __tablename__ = "department_settings"
    __table_args__ = (
        CheckConstraint("closing_min > opening_min", name="hours"),
        CheckConstraint("door_to_ct_target_min > 0 and ct_within_target_min > 0", name="targets"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    opening_min: Mapped[float] = mapped_column(Float, nullable=False, default=480.0)  # 08:00
    closing_min: Mapped[float] = mapped_column(Float, nullable=False, default=1200.0)  # 20:00
    door_to_ct_target_min: Mapped[float] = mapped_column(Float, nullable=False, default=25.0)
    ct_within_target_min: Mapped[float] = mapped_column(Float, nullable=False, default=60.0)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    __mapper_args__ = {"version_id_col": row_version}


class IntegrationMessage(Base):
    """Integration messages: FHIR between the simulated hospitals (mock network) and DICOM from CT scanners."""

    __tablename__ = "integration_messages"
    __table_args__ = (CheckConstraint("direction in ('inbound','outbound')", name="direction"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    from_hospital_id: Mapped[int | None] = mapped_column(ForeignKey("hospitals.id"))
    to_hospital_id: Mapped[int | None] = mapped_column(ForeignKey("hospitals.id"))
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    logical_id: Mapped[str | None] = mapped_column(String(64))
    transfer_id: Mapped[int | None] = mapped_column(ForeignKey("transfer_cases.id", ondelete="SET NULL"))
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    errors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
