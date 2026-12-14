"""Time helpers.

Storage is always timezone-aware UTC. Hospital-facing values (schedules, the
frontend contract) are expressed in Asia/Bangkok local time, often as
"minutes since local midnight" for the operational service day.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.core.config import get_settings

UTC = timezone.utc


def hospital_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().hospital_tz)


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:  # SQLite returns naive datetimes; they are stored as UTC
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def today_local() -> date:
    return utcnow().astimezone(hospital_tz()).date()


def day_origin(service_day: date) -> datetime:
    """UTC instant of local midnight for a service day."""
    return datetime.combine(service_day, time(0, 0), tzinfo=hospital_tz()).astimezone(UTC)


def at_minutes(service_day: date, minutes: float) -> datetime:
    return day_origin(service_day) + timedelta(minutes=minutes)


def to_minutes(service_day: date, dt: datetime | None) -> float | None:
    if dt is None:
        return None
    return (ensure_utc(dt) - day_origin(service_day)).total_seconds() / 60.0


def to_local_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return ensure_utc(dt).astimezone(hospital_tz()).isoformat()


def clock(minutes: float) -> str:
    m = int(minutes + 1e-6)
    return f"{(m // 60) % 24:02d}:{m % 60:02d}"
