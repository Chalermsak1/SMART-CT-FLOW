"""Empirical profiles for the synthetic generator.

A profile is a JSON file of *aggregate* statistics derived from public data (see app/datasets and the derive
scripts), stored in app/simulation/profile_data. The generator stays synthetic: profiles only shape when
emergencies arrive, which kinds and which ages. ``SMARTCT_SYNTHETIC_PROFILE=builtin`` restores the previous
hand-set assumptions (bit-for-bit).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from app.core.config import get_settings

log = logging.getLogger("smartct.profiles")
PROFILE_DIR = Path(__file__).with_name("profile_data")
SCHEMA = "smartct.synthetic-profile/1"
EMERGENCY_TYPES = ("stroke", "trauma", "pulmonary_embolism", "acute_abdomen")
AGE_BANDS = ("18-29", "30-39", "40-49", "50-59", "60-69", "70-79", "80+")


@dataclass(frozen=True)
class EmergencyProfile:
    source_id: str
    title: str
    hourly: np.ndarray  # 24 relative intensities, mean 1
    weekday: np.ndarray  # 7 factors, Monday first, mean 1
    type_mix: dict[str, float]
    age_bands: dict[str, float]


def _shares(d: object, keys: tuple[str, ...], name: str) -> list[str]:
    if not isinstance(d, dict) or set(d) != set(keys):
        return [f"{name}: expected keys {sorted(keys)}"]
    vals = list(d.values())
    if any(not isinstance(v, (int, float)) or v < 0 for v in vals) or abs(sum(vals) - 1.0) > 0.01:
        return [f"{name}: shares must be non-negative and sum to 1"]
    return []


def _series(x: object, n: int, name: str) -> list[str]:
    if not isinstance(x, list) or len(x) != n or any(not isinstance(v, (int, float)) or v < 0 for v in x):
        return [f"{name}: expected {n} non-negative numbers"]
    if abs(float(np.mean(x)) - 1.0) > 0.01:
        return [f"{name}: must be normalised to mean 1"]
    return []


def validate_profile(p: dict) -> list[str]:
    """Structural checks; an empty list means the profile is usable."""
    errors: list[str] = []
    if p.get("schema") != SCHEMA:
        errors.append(f"schema: expected {SCHEMA}")
    src = p.get("source") or {}
    if not src.get("url") or not src.get("years"):
        errors.append("source: url and years are required (provenance)")
    em = p.get("emergency")
    if not isinstance(em, dict):
        return errors + ["emergency: missing"]
    errors += _series(em.get("hourly_intensity"), 24, "emergency.hourly_intensity")
    errors += _series(em.get("weekday_factor"), 7, "emergency.weekday_factor")
    errors += _shares(em.get("type_mix"), EMERGENCY_TYPES, "emergency.type_mix")
    errors += _shares(em.get("age_bands"), AGE_BANDS, "emergency.age_bands")
    return errors


@lru_cache
def load_profile(name: str) -> dict:
    return json.loads((PROFILE_DIR / f"{name}.json").read_text(encoding="utf-8"))


@lru_cache
def _emergency_profile(name: str) -> EmergencyProfile | None:
    try:
        p = load_profile(name)
    except (OSError, ValueError) as exc:
        log.warning("synthetic profile %s unavailable (%s); using built-in assumptions", name, exc)
        return None
    errors = validate_profile(p)
    if errors:
        log.warning("synthetic profile %s rejected (%s); using built-in assumptions", name, "; ".join(errors))
        return None
    em = p["emergency"]
    return EmergencyProfile(source_id=p["id"], title=p["title"], hourly=np.array(em["hourly_intensity"], dtype=float),
                            weekday=np.array(em["weekday_factor"], dtype=float), type_mix=dict(em["type_mix"]),
                            age_bands=dict(em["age_bands"]))


def emergency_profile() -> EmergencyProfile | None:
    """The active emergency-demand profile, or None for the built-in assumptions."""
    if get_settings().synthetic_profile == "builtin":
        return None
    return _emergency_profile("nhamcs_ed_ct")


def sample_minutes(rng: np.random.Generator, hourly: np.ndarray, window: tuple[float, float], k: int) -> np.ndarray:
    """k arrival minutes in [window) from a piecewise-constant hour-of-day intensity."""
    lo, hi = window
    edges = [lo] + [60.0 * h for h in range(int(lo // 60) + 1, int(np.ceil(hi / 60)))] + [hi]
    segs = [(a, b) for a, b in zip(edges, edges[1:]) if b > a]
    weights = np.array([hourly[int(a // 60) % 24] * (b - a) for a, b in segs])
    idx = rng.choice(len(segs), size=k, p=weights / weights.sum())
    starts = np.array([segs[i][0] for i in idx])
    widths = np.array([segs[i][1] - segs[i][0] for i in idx])
    return starts + rng.random(k) * widths


# --- Road profile: inter-hospital route detour and free-flow speed (OpenStreetMap + OSRM) ----------------------
ROAD_SCHEMA = "smartct.road-profile/1"


@dataclass(frozen=True)
class RoadProfile:
    source_id: str
    title: str
    detour_bands: tuple[dict, ...]  # by straight-line km
    speed_bands: tuple[dict, ...]  # km/h by road km

    @staticmethod
    def _pick(bands: tuple[dict, ...], km: float) -> tuple[float, float]:
        from app.datasets.roads import band_for

        b = band_for(list(bands), km)
        return float(b["lognormal"]["median"]), float(b["lognormal"]["sigma"])

    def detour(self, straight_km: float) -> tuple[float, float]:
        """(median, log-sigma) of road km / straight km."""
        return self._pick(self.detour_bands, straight_km)

    def speed_kmh(self, road_km: float) -> tuple[float, float]:
        """(median, log-sigma) of free-flow speed in km/h."""
        return self._pick(self.speed_bands, road_km)


def validate_road_profile(p: dict) -> list[str]:
    errors: list[str] = []
    if p.get("schema") != ROAD_SCHEMA:
        errors.append(f"schema: expected {ROAD_SCHEMA}")
    if not (p.get("source") or {}).get("attribution"):
        errors.append("source.attribution is required (OpenStreetMap ODbL)")
    for key, lo, hi in (("detour_by_straight_km", 1.0, 3.0), ("speed_kmh_by_road_km", 5.0, 150.0)):
        bands = p.get(key)
        if not isinstance(bands, list) or not bands:
            errors.append(f"{key}: expected a non-empty list of bands")
            continue
        for b in bands:
            ln = b.get("lognormal") or {}
            if not (isinstance(b.get("km"), list) and len(b["km"]) == 2 and lo <= float(ln.get("median", 0)) <= hi
                    and 0 <= float(ln.get("sigma", -1)) < 1):
                errors.append(f"{key}: malformed band {b.get('km')}")
    return errors


@lru_cache
def _road_profile(name: str) -> RoadProfile | None:
    try:
        p = load_profile(name)
    except (OSError, ValueError) as exc:
        log.warning("road profile %s unavailable (%s); using built-in assumptions", name, exc)
        return None
    errors = validate_road_profile(p)
    if errors:
        log.warning("road profile %s rejected (%s); using built-in assumptions", name, "; ".join(errors))
        return None
    return RoadProfile(source_id=p["id"], title=p["title"], detour_bands=tuple(p["detour_by_straight_km"]),
                       speed_bands=tuple(p["speed_kmh_by_road_km"]))


def road_profile() -> RoadProfile | None:
    """The active road profile, or None for the built-in assumptions (51 km/h, nearly straight routes)."""
    if get_settings().synthetic_profile == "builtin":
        return None
    return _road_profile("osm_transfer_roads")
