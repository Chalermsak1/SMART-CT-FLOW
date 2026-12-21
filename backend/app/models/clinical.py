"""Patients, protocols, machines, examinations, preparation, scan sessions and the live queue."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Date, Float, ForeignKey, Index, Integer, String, UniqueConstraint, text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UTCDateTime

PATIENT_CATEGORIES = ("OPD", "IPD", "ICU", "ER", "TRANSFER")
MOBILITY = ("ambulatory", "wheelchair", "stretcher", "icu")
EXAM_STATUSES = (
    "requested", "pending_approval", "scheduled", "arrived", "preparing", "ready",
    "in_room", "scanning", "turnover", "completed", "cancelled",
)
STARTED_STATUSES = ("in_room", "scanning", "turnover", "completed")
PREP_KINDS = ("check_in", "screening", "lab_egfr", "gown", "iv_cannulation", "handover", "ed_transport")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} in ({', '.join(repr(v) for v in values)})"


class CTProtocol(Base):
    __tablename__ = "ct_protocols"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    body_region: Mapped[str] = mapped_column(String(32), nullable=False)
    base_scan_min: Mapped[float] = mapped_column(Float, nullable=False)
    scan_sigma: Mapped[float] = mapped_column(Float, nullable=False, default=0.15)
    contrast_policy: Mapped[str] = mapped_column(String(16), nullable=False)  # optional | always
    default_contrast_rate: Mapped[float] = mapped_column(Float, nullable=False)
    mix_weight: Mapped[float] = mapped_column(Float, nullable=False)


class CTMachine(Base, TimestampMixin):
    __tablename__ = "ct_machines"
    __table_args__ = (
        CheckConstraint("lane in ('fast_track','complex')", name="lane"),
        CheckConstraint("status in ('available','down','maintenance')", name="status"),
        CheckConstraint("progress_source in ('simulation','modality')", name="progress_source"),
    )

    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    lane: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="available")
    speed_factor: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    icu_capable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_weight_kg: Mapped[float] = mapped_column(Float, nullable=False, default=200)
    injector: Mapped[str] = mapped_column(String(16), nullable=False, default="single")
    injector_prime_min: Mapped[float] = mapped_column(Float, nullable=False, default=2.0)
    transport_from_ed_min: Mapped[float] = mapped_column(Float, nullable=False, default=1.5)
    staff_ready: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    down_reason: Mapped[str | None] = mapped_column(String(200))
    down_since: Mapped[datetime | None] = mapped_column(UTCDateTime)
    down_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # DICOM: the scanner's Application Entity title, and who reports room progress: the simulation, or the
    # scanner itself (MPPS) once the room is switched to "modality".
    ae_title: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    progress_source: Mapped[str] = mapped_column(String(10), nullable=False, default="simulation",
                                                 server_default="simulation")

    capabilities: Mapped[list[MachineCapability]] = relationship(back_populates="machine", cascade="all, delete-orphan")

    __mapper_args__ = {"version_id_col": row_version}


class MachineCapability(Base):
    __tablename__ = "machine_capabilities"
    __table_args__ = (UniqueConstraint("machine_id", "protocol_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    machine_id: Mapped[str] = mapped_column(ForeignKey("ct_machines.id", ondelete="CASCADE"), nullable=False)
    protocol_code: Mapped[str] = mapped_column(ForeignKey("ct_protocols.code"), nullable=False)
    supported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    contrast_supported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    setup_extra_min: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    preferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    machine: Mapped[CTMachine] = relationship(back_populates="capabilities")


class Patient(Base, TimestampMixin):
    """Pseudonymised synthetic patient. No names or real identifiers are stored."""

    __tablename__ = "patients"
    __table_args__ = (
        CheckConstraint(_in("category", PATIENT_CATEGORIES), name="category"),
        CheckConstraint(_in("mobility", MOBILITY), name="mobility"),
        CheckConstraint("weight_kg > 0 and weight_kg < 400", name="weight"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pseudo_id: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id"), nullable=False)
    category: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    mobility: Mapped[str] = mapped_column(String(12), nullable=False)
    isolation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Restricted clinical attributes (clinical:read permission) ------------------------
    age_band: Mapped[str] = mapped_column(String(8), nullable=False)
    sex: Mapped[str] = mapped_column(String(1), nullable=False)
    # None means "not known": nobody has answered yet. Never read None as "no" (see catalog.planning_weight).
    weight_kg: Mapped[float | None] = mapped_column(Float)
    egfr: Mapped[float | None] = mapped_column(Float)
    egfr_recent: Mapped[bool | None] = mapped_column(Boolean)
    contrast_allergy: Mapped[bool | None] = mapped_column(Boolean)
    iv_in_situ: Mapped[bool | None] = mapped_column(Boolean)
    prior_room_min: Mapped[float | None] = mapped_column(Float)
    clinical_note: Mapped[str | None] = mapped_column(String(300))
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    exams: Mapped[list[ExaminationOrder]] = relationship(back_populates="patient")


class ExaminationOrder(Base, TimestampMixin):
    __tablename__ = "examination_orders"
    __table_args__ = (
        CheckConstraint(_in("status", EXAM_STATUSES), name="status"),
        CheckConstraint("priority between 1 and 3", name="priority"),
        CheckConstraint(_in("category", PATIENT_CATEGORIES), name="category"),
        Index("ix_exam_day_status", "service_day", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    accession: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="RESTRICT"), nullable=False, index=True)
    protocol_code: Mapped[str] = mapped_column(ForeignKey("ct_protocols.code"), nullable=False)
    contrast: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    category: Mapped[str] = mapped_column(String(10), nullable=False)
    # Clinical priority: 1 = STAT/emergency, 2 = urgent, 3 = routine. Set by authorised staff only.
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    priority_set_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    priority_reason: Mapped[str | None] = mapped_column(String(200))
    is_emergency: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    service_day: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="scheduled")
    preferred_lane: Mapped[str] = mapped_column(String(16), nullable=False, default="fast_track")
    assigned_machine_id: Mapped[str | None] = mapped_column(ForeignKey("ct_machines.id"))
    rerouted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    requested_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    appointment_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    expected_arrival_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    arrived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ready_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    room_in_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    scan_start_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    scan_end_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    room_out_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    # Predicted in-room occupancy (positioning + in-room setup + scan + turnover), minutes.
    est_p50: Mapped[float | None] = mapped_column(Float)
    est_p80: Mapped[float | None] = mapped_column(Float)
    est_p90: Mapped[float | None] = mapped_column(Float)
    actual_room_min: Mapped[float | None] = mapped_column(Float)
    active_prep_min: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    patient: Mapped[Patient] = relationship(back_populates="exams")
    prep_tasks: Mapped[list[PreparationTask]] = relationship(
        back_populates="exam", cascade="all, delete-orphan", order_by="PreparationTask.seq")
    session: Mapped[ScanSession | None] = relationship(back_populates="exam", uselist=False)

    __mapper_args__ = {"version_id_col": row_version}

    @property
    def started(self) -> bool:
        return self.room_in_at is not None


class PreparationTask(Base):
    __tablename__ = "preparation_tasks"
    __table_args__ = (
        UniqueConstraint("exam_id", "kind"),
        CheckConstraint(_in("kind", PREP_KINDS), name="kind"),
        CheckConstraint("status in ('pending','in_progress','done','waived')", name="status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exam_id: Mapped[int] = mapped_column(ForeignKey("examination_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    uses_bay: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending")
    est_min: Mapped[float] = mapped_column(Float, nullable=False)
    actual_min: Mapped[float | None] = mapped_column(Float)
    bay: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    completed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(String(200))  # e.g. "reported by the ambulance crew", waiver reason

    exam: Mapped[ExaminationOrder] = relationship(back_populates="prep_tasks")


class ScanSession(Base):
    """One occupancy of a CT room. An active session is never interrupted by the scheduler."""

    __tablename__ = "scan_sessions"
    __table_args__ = (
        CheckConstraint("status in ('active','completed')", name="status"),
        CheckConstraint("source in ('simulation','modality')", name="source"),
        Index("uq_active_session_per_machine", "machine_id", unique=True,
              sqlite_where=text("status = 'active'"), postgresql_where=text("status = 'active'")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exam_id: Mapped[int] = mapped_column(ForeignKey("examination_orders.id"), unique=True, nullable=False)
    machine_id: Mapped[str] = mapped_column(ForeignKey("ct_machines.id"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="active")
    room_in_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    scan_start_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    scan_end_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    room_out_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    positioning_min: Mapped[float | None] = mapped_column(Float)
    setup_min: Mapped[float | None] = mapped_column(Float)
    scan_min: Mapped[float | None] = mapped_column(Float)
    turnover_min: Mapped[float | None] = mapped_column(Float)
    total_room_min: Mapped[float | None] = mapped_column(Float)
    predicted_p50: Mapped[float | None] = mapped_column(Float)
    predicted_p90: Mapped[float | None] = mapped_column(Float)
    started_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="simulation", server_default="simulation")

    exam: Mapped[ExaminationOrder] = relationship(back_populates="session")


class QueueEntry(Base):
    """Live, materialised queue derived from the active schedule plan.

    planned_* comes from the approved (immutable) plan; projected_* is the live
    re-timing from the current state and predicted durations.
    """

    __tablename__ = "queue_entries"
    __table_args__ = (
        CheckConstraint("status in ('waiting','in_progress','done','removed')", name="status"),
        Index("ix_queue_machine_status_pos", "machine_id", "status", "position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exam_id: Mapped[int] = mapped_column(ForeignKey("examination_orders.id", ondelete="CASCADE"), unique=True, nullable=False)
    machine_id: Mapped[str] = mapped_column(ForeignKey("ct_machines.id"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("schedule_plans.id"))
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="waiting")
    planned_start_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    planned_end_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    projected_start_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    projected_end_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    lane_assist: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    meta: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    exam: Mapped[ExaminationOrder] = relationship()


class SimTruth(Base):
    """Synthetic ground truth used ONLY by the simulator to play out reality.

    Predictors and the scheduler never read this table.
    """

    __tablename__ = "sim_truth"

    exam_id: Mapped[int] = mapped_column(ForeignKey("examination_orders.id", ondelete="CASCADE"), primary_key=True)
    arrival_lateness_min: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    prep: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    positioning: Mapped[float] = mapped_column(Float, nullable=False)
    setup: Mapped[float] = mapped_column(Float, nullable=False)
    scan: Mapped[float] = mapped_column(Float, nullable=False)
    turnover: Mapped[float] = mapped_column(Float, nullable=False)
    iv_in_room: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class PerformedProcedureStep(Base):
    """A DICOM Modality Performed Procedure Step reported by a scanner (PS3.4 F.7). Times on the simulated clock
    are when the system received the report; the scanner's own clock readings are kept as reported."""

    __tablename__ = "dicom_mpps"
    __table_args__ = (CheckConstraint("status in ('IN PROGRESS','COMPLETED','DISCONTINUED')", name="status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sop_instance_uid: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    machine_id: Mapped[str | None] = mapped_column(ForeignKey("ct_machines.id"), index=True)
    exam_id: Mapped[int | None] = mapped_column(ForeignKey("examination_orders.id", ondelete="SET NULL"), index=True)
    station_ae: Mapped[str] = mapped_column(String(16), nullable=False)
    calling_ae: Mapped[str] = mapped_column(String(16), nullable=False)
    accession: Mapped[str | None] = mapped_column(String(20))
    study_uid: Mapped[str | None] = mapped_column(String(64))
    unscheduled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reported_start: Mapped[str | None] = mapped_column(String(32))
    reported_end: Mapped[str | None] = mapped_column(String(32))
    # Staff released the room because the scanner never reported the end ("Room free"); the reported status is kept.
    released_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    released_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
