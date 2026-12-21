"""Hospitals, roles and users."""

from __future__ import annotations

from sqlalchemy import JSON, Boolean, CheckConstraint, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin


class Hospital(Base, TimestampMixin):
    __tablename__ = "hospitals"
    __table_args__ = (CheckConstraint("role in ('referring','receiving')", name="role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    # Synthetic map coordinates in km on the demo region map (no real geography).
    map_x: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    map_y: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    fhir_base_url: Mapped[str | None] = mapped_column(String(200))


class RoleDef(Base):
    __tablename__ = "roles"

    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    description: Mapped[str] = mapped_column(String(200), nullable=False)
    permissions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(ForeignKey("roles.name"), nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(100), nullable=False)
    hospital_id: Mapped[int | None] = mapped_column(ForeignKey("hospitals.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Raised on sign-out: every token issued before (any browser, any script) stops working at once.
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    hospital: Mapped[Hospital | None] = relationship()
