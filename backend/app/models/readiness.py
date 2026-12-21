"""The readiness card's facts: one current row per patient and item. Its history is the append-only audit log."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UTCDateTime

FACT_KEYS = ("prev_contrast_reaction", "kidney_risk", "egfr", "iv_line", "weight", "outside_imaging")
FACT_STATUSES = ("reported", "checked", "differs")
CHANNELS = ("phone", "line", "radio", "paper", "patient", "crew", "ed", "moph_refer")


class ReadinessFact(Base, TimestampMixin):
    __tablename__ = "readiness_facts"
    __table_args__ = (
        UniqueConstraint("patient_id", "key"),
        CheckConstraint("status in (" + ", ".join(repr(s) for s in FACT_STATUSES) + ")", name="status"),
        CheckConstraint("key in (" + ", ".join(repr(s) for s in FACT_KEYS) + ")", name="fact_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String(24), nullable=False)
    value: Mapped[object | None] = mapped_column(JSON)  # the current value (from the original once checked)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    reported_value: Mapped[object | None] = mapped_column(JSON)  # what was reported, kept when it differs
    channel: Mapped[str] = mapped_column(String(12), nullable=False)
    source_note: Mapped[str | None] = mapped_column(String(120))
    happened_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    first_recorded_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)  # never changes: "known by"
    recorded_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    checked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ack_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    ack_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision: Mapped[dict | None] = mapped_column(JSON)  # outside imaging: {"choice": "use"|"repeat", "reason": ...}
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
