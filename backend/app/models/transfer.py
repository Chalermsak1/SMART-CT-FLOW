"""Inter-hospital transfers, ambulance telemetry (simulated) and emergency cases."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, CheckConstraint, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UTCDateTime
from app.models.clinical import ExaminationOrder, Patient

TRANSFER_STATUSES = ("requested", "accepted", "patient_ready", "departed", "arrived", "ct_ready", "scanned", "cancelled")
EMERGENCY_TYPES = ("stroke", "trauma", "pulmonary_embolism", "acute_abdomen")
EMERGENCY_STATUSES = ("received", "proposed", "approved", "rejected", "in_scan", "completed", "cancelled")
EMERGENCY_SOURCES = ("ed", "ems", "referral")  # at the ED door / ambulance pre-alert / referring-hospital pre-alert


class TransferCase(Base, TimestampMixin):
    __tablename__ = "transfer_cases"
    __table_args__ = (
        CheckConstraint("status in (" + ", ".join(repr(s) for s in TRANSFER_STATUSES) + ")", name="status"),
        CheckConstraint("urgency in ('urgent','semi_urgent')", name="urgency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    exam_id: Mapped[int | None] = mapped_column(ForeignKey("examination_orders.id"), unique=True)
    referring_hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id"), nullable=False)
    receiving_hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="requested", index=True)
    urgency: Mapped[str] = mapped_column(String(12), nullable=False, default="semi_urgent")
    clinical_summary: Mapped[str | None] = mapped_column(String(300))  # restricted

    requested_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    requested_recorded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    accepted_recorded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    accepted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    accepting_physician: Mapped[str | None] = mapped_column(String(120))
    acceptance_channel: Mapped[str | None] = mapped_column(String(24))
    planned_departure_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    patient_ready_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    patient_ready_recorded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    departed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    departed_recorded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    arrived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    arrived_recorded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ct_ready_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ct_ready_recorded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_recorded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cancel_reason: Mapped[str | None] = mapped_column(String(200))
    manual_eta_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    manual_eta_note: Mapped[str | None] = mapped_column(String(200))

    route: Mapped[list] = mapped_column(JSON, nullable=False, default=list)  # [[x_km, y_km], ...]
    distance_km: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    progress_km: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    position: Mapped[list | None] = mapped_column(JSON)
    speed_kmh: Mapped[float | None] = mapped_column(Float)
    traffic_delay_min: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    predicted_arrival_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    arrival_low_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    arrival_high_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    predicted_ct_ready_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    internal_prep_min: Mapped[float | None] = mapped_column(Float)
    pre_registered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    buffer_reserved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fhir_service_request_id: Mapped[str | None] = mapped_column(String(64))
    fhir_task_id: Mapped[str | None] = mapped_column(String(64))
    # Simulation-only ground truth (traffic events, speeds). Never used by the ETA predictor.
    sim_profile: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    patient: Mapped[Patient] = relationship()
    exam: Mapped[ExaminationOrder | None] = relationship()

    __mapper_args__ = {"version_id_col": row_version}


class AmbulanceEvent(Base):
    __tablename__ = "ambulance_events"
    __table_args__ = (
        CheckConstraint("kind in ('dispatched','departed','gps','traffic_delay','eta_update','arrived')", name="kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transfer_id: Mapped[int] = mapped_column(ForeignKey("transfer_cases.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    recorded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    x: Mapped[float | None] = mapped_column(Float)
    y: Mapped[float | None] = mapped_column(Float)
    progress_km: Mapped[float | None] = mapped_column(Float)
    remaining_km: Mapped[float | None] = mapped_column(Float)
    speed_kmh: Mapped[float | None] = mapped_column(Float)
    eta_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    eta_low_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    eta_high_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    delay_min: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(String(200))


class EmergencyCase(Base, TimestampMixin):
    __tablename__ = "emergency_cases"
    __table_args__ = (
        CheckConstraint("emergency_type in (" + ", ".join(repr(s) for s in EMERGENCY_TYPES) + ")", name="type"),
        CheckConstraint("status in (" + ", ".join(repr(s) for s in EMERGENCY_STATUSES) + ")", name="status"),
        CheckConstraint("case_type is null or case_type in ('case1','case2','single','both_idle')", name="case_type"),
        CheckConstraint("source in (" + ", ".join(repr(s) for s in EMERGENCY_SOURCES) + ")", name="source"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), nullable=False)
    exam_id: Mapped[int] = mapped_column(ForeignKey("examination_orders.id"), unique=True, nullable=False)
    emergency_type: Mapped[str] = mapped_column(String(24), nullable=False)
    # Expected arrival until the patient is at the door (pre-alert), then the actual arrival.
    door_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="received", index=True)
    source: Mapped[str] = mapped_column(String(12), nullable=False, default="ed", server_default="ed")
    prealert_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # when the pre-alert was received
    expected_door_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # the latest announced arrival time
    stand_down_reason: Mapped[str | None] = mapped_column(String(200))
    case_type: Mapped[str | None] = mapped_column(String(12))
    analysis: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    recommended_machine_id: Mapped[str | None] = mapped_column(ForeignKey("ct_machines.id"))
    proposed_plan_id: Mapped[int | None] = mapped_column(ForeignKey("schedule_plans.id", use_alter=True))
    approved_plan_id: Mapped[int | None] = mapped_column(ForeignKey("schedule_plans.id", use_alter=True))
    predicted_door_to_ct: Mapped[float | None] = mapped_column(Float)
    actual_door_to_ct: Mapped[float | None] = mapped_column(Float)
    # When the current wait for approval began (first proposal, or first after a rejection) and how many times it
    # has been escalated since; the wait ends on approval, rejection or stand-down (A-01).
    awaiting_since: Mapped[datetime | None] = mapped_column(UTCDateTime)
    approval_escalations: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    exam: Mapped[ExaminationOrder] = relationship()
    patient: Mapped[Patient] = relationship()
