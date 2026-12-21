"""Ambulance ETA and CT-ready prediction for inter-hospital transfers.

    CT-Ready Time = Hospital Arrival ETA + Internal Preparation Time

Positions come from the *simulated* GPS feed (synthetic route on a synthetic
map). The predictor only sees what a real system would see: departure time,
distance travelled (GPS pings), observed speed and reported traffic delays.
It never reads the simulator's ground-truth traffic profile.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from app.core import catalog as C

EXPECTED_SPEED_KM_PER_MIN = 0.85  # ~51 km/h average for an urgent inter-facility transfer
TRAFFIC_ALLOWANCE_MIN_PER_KM = 0.06  # historical congestion allowance
ARRIVAL_TO_CT_TRANSPORT_MIN = 2.0
_ACTIVE = object()


def expected_speed_km_per_min(distance_km: float, *, profile: object = _ACTIVE) -> float:
    """Base speed before live GPS: the free-flow routing estimate for a route of this length (road profile from
    OpenStreetMap + OSRM), else the built-in 51 km/h. A deployment would ask its routing engine per route."""
    from app.simulation.empirical import road_profile

    prof = road_profile() if profile is _ACTIVE else profile
    if prof is None:
        return EXPECTED_SPEED_KM_PER_MIN
    return prof.speed_kmh(distance_km)[0] / 60.0


def _base_speed_label() -> str:
    from app.simulation.empirical import road_profile

    return "routing estimate" if road_profile() is not None else "assumed average"


def route_length(route: list[list[float]]) -> float:
    return sum(math.dist(a, b) for a, b in zip(route, route[1:]))


def point_at(route: list[list[float]], km: float) -> list[float]:
    if not route:
        return [0.0, 0.0]
    remaining = max(0.0, km)
    for a, b in zip(route, route[1:]):
        seg = math.dist(a, b)
        if remaining <= seg and seg > 0:
            f = remaining / seg
            return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f]
        remaining -= seg
    return list(route[-1])


@dataclass
class InternalPrep:
    handover: float
    registration: float
    iv_cannulation: float
    screening: float
    transport_to_ct: float
    pre_registered: bool

    @property
    def total(self) -> float:
        return self.handover + self.registration + self.iv_cannulation + self.screening + self.transport_to_ct

    def as_dict(self) -> dict:
        return {"handover": self.handover, "registration": self.registration, "iv_cannulation": self.iv_cannulation,
                "screening": self.screening, "transport_to_ct": self.transport_to_ct,
                "pre_registered": self.pre_registered, "total": round(self.total, 2)}


def internal_prep(*, pre_registered: bool, contrast: bool, iv_in_situ: bool) -> InternalPrep:
    return InternalPrep(
        handover=C.PREP["handover"][0],
        registration=C.TRANSFER_REGISTRATION_PREREGISTERED_MIN if pre_registered else C.TRANSFER_REGISTRATION_MANUAL_MIN,
        iv_cannulation=C.PREP["iv_cannulation"][0] if contrast and not iv_in_situ else 0.0,
        # Contrast safety screening travels with the FHIR referral when pre-registered.
        screening=0.0 if (pre_registered or not contrast) else C.PREP["screening"][0],
        transport_to_ct=ARRIVAL_TO_CT_TRANSPORT_MIN,
        pre_registered=pre_registered,
    )


@dataclass
class EtaPrediction:
    now: float
    phase: str  # not_departed | en_route | arrived
    remaining_km: float
    speed_used_km_per_min: float
    arrival_p50: float
    arrival_low: float
    arrival_high: float
    ct_ready_p50: float
    ct_ready_p80: float
    ct_ready_p90: float
    prep: InternalPrep
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        r = lambda v: round(v, 2)  # noqa: E731
        return {"now": r(self.now), "phase": self.phase, "remaining_km": r(self.remaining_km),
                "speed_used_kmh": r(self.speed_used_km_per_min * 60),
                "arrival_p50": r(self.arrival_p50), "arrival_low": r(self.arrival_low),
                "arrival_high": r(self.arrival_high), "ct_ready_p50": r(self.ct_ready_p50),
                "ct_ready_p80": r(self.ct_ready_p80), "ct_ready_p90": r(self.ct_ready_p90),
                "internal_prep": self.prep.as_dict(), "notes": self.notes}


def predict_eta(*, now: float, distance_km: float, progress_km: float, departed_at: float | None,
                planned_departure: float | None, arrived_at: float | None = None,
                observed_speed_km_per_min: float | None = None, reported_delay_remaining_min: float = 0.0,
                prep: InternalPrep, manual_arrival_at: float | None = None) -> EtaPrediction:
    notes: list[str] = []
    base, basis = expected_speed_km_per_min(distance_km), _base_speed_label()
    if arrived_at is not None:
        ready = arrived_at + prep.total
        return EtaPrediction(now, "arrived", 0.0, 0.0, arrived_at, arrived_at, arrived_at,
                             ready, ready + 1.0, ready + 2.0, prep, ["patient arrived — CT-ready from internal prep"])
    if manual_arrival_at is not None:
        remaining = distance_km if departed_at is None else max(0.0, distance_km - progress_km)
        phase = "not_departed" if departed_at is None else "en_route"
        p50 = max(now, manual_arrival_at)
        travel = max(0.0, p50 - now)
        speed = (remaining / travel) if travel > 0.5 and remaining > 0 else base
        sigma = 1.0 + 0.10 * travel
        notes.append("manual ETA reported by staff")
    elif departed_at is None:
        start = max(now, planned_departure if planned_departure is not None else now)
        travel = distance_km / base + distance_km * TRAFFIC_ALLOWANCE_MIN_PER_KM
        speed = base
        remaining = distance_km
        notes.append(f"not yet departed — ETA from planned departure and {basis} ({base * 60:.0f} km/h)")
        sigma = 2.0 + 0.12 * travel
        phase = "not_departed"
        p50 = start + travel
    else:
        remaining = max(0.0, distance_km - progress_km)
        speed = base
        if observed_speed_km_per_min is not None and observed_speed_km_per_min > 0.05:
            # Blend the live (simulated GPS) speed with the base speed (live gets more weight close in).
            w = 0.6
            speed = w * observed_speed_km_per_min + (1 - w) * base
            notes.append(f"live speed {observed_speed_km_per_min * 60:.0f} km/h blended with {basis} {base * 60:.0f} km/h")
        frac = remaining / distance_km if distance_km > 0 else 0.0
        travel = remaining / speed + remaining * TRAFFIC_ALLOWANCE_MIN_PER_KM * frac + reported_delay_remaining_min
        if reported_delay_remaining_min > 0:
            notes.append(f"reported traffic hold +{reported_delay_remaining_min:.1f} min")
        sigma = 0.6 + 0.10 * travel
        start = now
        phase = "en_route"
        p50 = start + travel
    low = max(now, p50 - 1.0 * sigma)
    high = p50 + 1.6 * sigma  # right-skewed: delays are more likely than early arrival
    prep_sigma = 0.25 * prep.total
    ready50 = p50 + prep.total
    ready80 = p50 + 0.8416 * sigma + prep.total + 0.8416 * prep_sigma * 0.5
    ready90 = p50 + 1.2816 * sigma * 1.25 + prep.total + 1.2816 * prep_sigma * 0.5
    return EtaPrediction(now, phase, remaining, speed, p50, low, high, ready50, ready80, ready90, prep, notes)
