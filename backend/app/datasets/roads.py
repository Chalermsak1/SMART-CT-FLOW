"""Derive inter-hospital road statistics (detour factor and free-flow speed) from routed hospital pairs.

Input pairs come from an OSRM routing engine over OpenStreetMap data, between hospital locations of one region
(scripts/derive_road_profile.py). Only aggregate quantiles and log-normal fits are kept. Free-flow car routing
has no live traffic: congestion and incidents stay synthetic in the generator.
"""

from __future__ import annotations

import math
from datetime import date

import numpy as np

DETOUR_BANDS = ((5.0, 20.0), (20.0, 40.0), (40.0, 70.0))  # straight-line km
SPEED_BANDS = ((5.0, 25.0), (25.0, 50.0), (50.0, 100.0))  # road km


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance between (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def _summary(x: np.ndarray, digits: int) -> dict:
    logs = np.log(x)
    return {"n": int(len(x)), "p10": round(float(np.percentile(x, 10)), digits),
            "p50": round(float(np.median(x)), digits), "p90": round(float(np.percentile(x, 90)), digits),
            "lognormal": {"median": round(float(np.exp(np.median(logs))), digits),
                          "sigma": round(float(np.std(logs, ddof=1)) if len(x) > 1 else 0.0, 4)}}


def derive_road_profile(pairs: list[dict], *, region: str, source: dict, min_records: int = 30) -> dict:
    """pairs: dicts with straight_km, road_km and duration_min. Detour = road / straight, banded by straight
    distance; free-flow speed = road km / hour, banded by road distance."""
    s = np.array([p["straight_km"] for p in pairs], dtype=float)
    r = np.array([p["road_km"] for p in pairs], dtype=float)
    t = np.array([p["duration_min"] for p in pairs], dtype=float)
    ok = (s > 0) & (r > 0) & (t > 0)
    s, r, t = s[ok], r[ok], t[ok]
    detour, speed = r / s, r / (t / 60.0)
    flagged: list[str] = []

    def bands(edges, key, values, digits):  # noqa: ANN001
        out = []
        for lo, hi in edges:
            m = (key >= lo) & (key < hi)
            if m.sum() == 0:
                flagged.append(f"{lo:g}-{hi:g} km (n=0)")
                continue
            if m.sum() < min_records:
                flagged.append(f"{lo:g}-{hi:g} km (n={int(m.sum())})")
            out.append({"km": [lo, hi], **_summary(values[m], digits)})
        return out

    return {
        "schema": "smartct.road-profile/1",
        "id": f"osm-transfer-roads-{region.lower().replace(' ', '-')}",
        "title": f"Inter-hospital road routes, {region} (OpenStreetMap + OSRM)",
        "generated": date.today().isoformat(),
        "region": region,
        "source": source,
        "derivation": {
            "script": "scripts/derive_road_profile.py (logic: app/datasets/roads.py)",
            "pairs": "hospital-to-hospital routes (amenity=hospital) within the straight-line range of the bands",
            "detour": "road km / great-circle km, banded by great-circle km",
            "speed": "road km / free-flow car duration (OSRM car profile), km/h, banded by road km",
        },
        "pairs": int(len(s)),
        "detour_by_straight_km": bands(DETOUR_BANDS, s, detour, 3),
        "speed_kmh_by_road_km": bands(SPEED_BANDS, r, speed, 1),
        "reliability": {"min_records_per_cell": min_records, "flagged": flagged},
        "caveats": [
            "Free-flow routing: no live or historical traffic. Peak-hour speeds are lower; an ambulance with "
            "lights may be faster. Congestion and incidents remain synthetic in the generator.",
            "One region; hospital tags in OpenStreetMap may include clinics and miss some hospitals.",
        ],
    }


def band_for(bands: list[dict], km: float) -> dict | None:
    """The band containing km, else the nearest one."""
    if not bands:
        return None
    for b in bands:
        if b["km"][0] <= km < b["km"][1]:
            return b
    return min(bands, key=lambda b: min(abs(km - b["km"][0]), abs(km - b["km"][1])))
