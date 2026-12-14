"""Simulated operational clock (synthetic day). Separate from wall-clock time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.timeutil import at_minutes, clock, to_minutes
from app.models import SimState


@dataclass(frozen=True)
class SimNow:
    day: date
    minute: float

    @property
    def utc(self) -> datetime:
        return at_minutes(self.day, self.minute)

    def at(self, minute: float) -> datetime:
        return at_minutes(self.day, minute)

    def minutes(self, dt: datetime | None) -> float | None:
        return to_minutes(self.day, dt)

    @property
    def label(self) -> str:
        return clock(self.minute)


def get_state(db: Session) -> SimState:
    st = db.get(SimState, 1)
    if st is None:
        raise Conflict("No synthetic operational day has been seeded yet (POST /api/v1/simulation/reset)")
    return st


def sim_now(db: Session) -> SimNow:
    st = get_state(db)
    return SimNow(st.service_day, st.sim_minute)
