"""Emergency demand forecasting and flexible buffer recommendation.

Extensible interface: any ``Forecaster`` with ``fit(history)`` / ``forecast(start_hour, horizon)``.
The default is a transparent seasonal (hour-of-day x weekday) Poisson baseline
with an exponentially smoothed level, fitted on synthetic history when real
history is unavailable. Buffers are sized from the Poisson P90 demand.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

import numpy as np

EMERGENCY_SLOT_MIN = 12.0

# Built-in (assumed) hour-of-day intensity, used when SMARTCT_SYNTHETIC_PROFILE=builtin or no profile loads.
HOURLY_PROFILE = np.array([
    0.35, 0.30, 0.25, 0.22, 0.22, 0.28, 0.45, 0.70, 0.95, 1.15, 1.30, 1.35,
    1.25, 1.15, 1.10, 1.15, 1.25, 1.40, 1.45, 1.30, 1.05, 0.85, 0.65, 0.45,
])
WEEKDAY_FACTOR = np.array([1.05, 1.0, 0.98, 1.0, 1.08, 1.12, 0.95])


_ACTIVE = object()


def history_shape(profile: object = _ACTIVE) -> tuple[np.ndarray, np.ndarray, str]:
    """(hour-of-day profile, Monday-first weekday factors, label) — empirical when a profile is active."""
    from app.simulation.empirical import emergency_profile

    prof = emergency_profile() if profile is _ACTIVE else profile
    if prof is None:
        return HOURLY_PROFILE, WEEKDAY_FACTOR, "built-in assumed shape"
    return prof.hourly, prof.weekday, f"shape from {prof.title}"


def synthetic_history(days: int = 56, daily_mean: float = 9.0, seed: int = 11, *, profile: object = _ACTIVE) -> np.ndarray:
    """Hourly emergency CT counts, shape (days*24,), starting on a Monday. Synthetic Poisson process whose
    hour-of-day and weekday shape come from the active empirical profile (or the built-in assumption)."""
    hourly, weekday, _ = history_shape(profile)
    rng = np.random.default_rng(seed)
    base = daily_mean / hourly.sum()
    out = []
    for d in range(days):
        trend = 1.0 + 0.002 * d
        lam = base * hourly * weekday[d % 7] * trend
        out.append(rng.poisson(lam))
    return np.concatenate(out).astype(float)


def poisson_quantile(lam: float, q: float) -> int:
    if lam <= 0:
        return 0
    k, p = 0, math.exp(-lam)
    cdf = p
    while cdf < q and k < 1000:
        k += 1
        p *= lam / k
        cdf += p
    return k


class Forecaster(Protocol):
    name: str

    def fit(self, hourly: np.ndarray) -> None: ...

    def forecast(self, start_hour_index: int, horizon: int) -> np.ndarray: ...


class SeasonalPoissonForecaster:
    name = "seasonal-poisson-ses-1.0"

    def __init__(self, alpha: float = 0.08):
        self.alpha = alpha
        self.season: np.ndarray | None = None  # 168 hour-of-week means (normalised)
        self.level = 1.0

    def fit(self, hourly: np.ndarray) -> None:
        n = len(hourly) - len(hourly) % 168
        if n < 168:
            raise ValueError("need at least one week of hourly history")
        weeks = hourly[:n].reshape(-1, 168)
        season = weeks.mean(axis=0) + 1e-3
        self.season = season / season.mean()
        # Exponentially smoothed level of the de-seasonalised series.
        level = float(hourly[:168].mean()) or 0.1
        for i, v in enumerate(hourly):
            expected = self.season[i % 168]
            level = (1 - self.alpha) * level + self.alpha * (v / expected)
        self.level = level

    def forecast(self, start_hour_index: int, horizon: int) -> np.ndarray:
        assert self.season is not None, "fit() first"
        return np.array([self.level * self.season[(start_hour_index + h) % 168] for h in range(horizon)])


@dataclass
class BufferRecommendation:
    hour: int
    expected: float
    p90_count: int
    buffer_min: float


def recommend_buffers(lams: np.ndarray, start_hour: int, machines: int = 2) -> list[BufferRecommendation]:
    recs = []
    for i, lam in enumerate(lams):
        k90 = poisson_quantile(float(lam), 0.9)
        recs.append(BufferRecommendation(hour=(start_hour + i) % 24, expected=round(float(lam), 3), p90_count=k90,
                                         buffer_min=round(k90 * EMERGENCY_SLOT_MIN / machines, 1)))
    return recs


def backtest(hourly: np.ndarray, holdout_days: int = 7) -> dict:
    """Compare against a naive 'same hour last week' forecast on the final week."""
    split = len(hourly) - holdout_days * 24
    f = SeasonalPoissonForecaster()
    f.fit(hourly[:split])
    pred = f.forecast(split, holdout_days * 24)
    actual = hourly[split:]
    naive = hourly[split - 168: split - 168 + len(actual)]
    return {
        "mae_model": round(float(np.mean(np.abs(actual - pred))), 4),
        "mae_naive_last_week": round(float(np.mean(np.abs(actual - naive))), 4),
        "holdout_hours": int(len(actual)),
        "daily_total_actual": round(float(actual.sum() / holdout_days), 2),
        "daily_total_forecast": round(float(pred.sum() / holdout_days), 2),
    }
