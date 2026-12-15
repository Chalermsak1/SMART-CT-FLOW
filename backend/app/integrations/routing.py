"""Minimal client for an OSRM-compatible routing engine (``/route/v1/driving``).

Used offline to calibrate the synthetic transfer model (scripts/derive_road_profile.py). The live system does
not route on a real map: its hospitals sit on a synthetic map. Run OSRM locally (docker image
ghcr.io/project-osrm/osrm-backend) rather than sending coordinates to a public demo server.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass


class RoutingError(RuntimeError):
    pass


@dataclass(frozen=True)
class Route:
    distance_km: float
    duration_min: float


def parse_route_response(payload: dict) -> Route:
    if payload.get("code") != "Ok" or not payload.get("routes"):
        raise RoutingError(f"routing failed: {payload.get('code')} {payload.get('message', '')}".strip())
    r = payload["routes"][0]
    return Route(distance_km=float(r["distance"]) / 1000.0, duration_min=float(r["duration"]) / 60.0)


class OSRMClient:
    def __init__(self, base_url: str, timeout: float = 10.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def route(self, a: tuple[float, float], b: tuple[float, float]) -> Route:
        """Driving route between (lat, lon) points (OSRM takes lon,lat)."""
        url = f"{self.base_url}/route/v1/driving/{a[1]:.6f},{a[0]:.6f};{b[1]:.6f},{b[0]:.6f}?overview=false"
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as resp:  # noqa: S310 - configured base URL
                return parse_route_response(json.loads(resp.read()))
        except RoutingError:
            raise
        except Exception as exc:  # noqa: BLE001 - network / decode errors surface as RoutingError
            raise RoutingError(f"routing engine unreachable at {self.base_url}: {exc}") from exc
