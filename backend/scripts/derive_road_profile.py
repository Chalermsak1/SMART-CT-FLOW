"""Derive app/simulation/profile_data/osm_transfer_roads.json: road detour and free-flow speed between hospitals.

    pip install -r requirements-data.txt                       # pyosmium, to read hospitals from the extract
    # 1. a regional OpenStreetMap extract (here BBBike's Bangkok metro extract) into backend/.cache/datasets/osm
    # 2. a local OSRM over it:
    #    docker run --rm -v $PWD:/data ghcr.io/project-osrm/osrm-backend osrm-extract -p /opt/car.lua /data/region.osm.pbf
    #    … osrm-partition /data/region.osrm ; … osrm-customize /data/region.osrm
    #    docker run -p 127.0.0.1:18095:5000 -v $PWD:/data ghcr.io/project-osrm/osrm-backend osrm-routed --algorithm mld /data/region.osrm
    python scripts/derive_road_profile.py --osrm http://localhost:18095 --osrm-version v26.11.0 \
        --region "Bangkok metropolitan region"

Map data © OpenStreetMap contributors (ODbL). Only aggregate statistics are written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path

import _bootstrap  # noqa: F401

from app.datasets import roads as R
from app.integrations.routing import OSRMClient, RoutingError
from app.simulation import empirical as E

CACHE = Path(__file__).resolve().parents[1] / ".cache" / "datasets" / "osm"


def hospitals(pbf: Path) -> list[tuple[float, float]]:
    """(lat, lon) of amenity=hospital nodes and the centroid of hospital ways."""
    import osmium

    pts: list[tuple[float, float]] = []

    class H(osmium.SimpleHandler):
        def node(self, n):  # noqa: ANN001
            if n.tags.get("amenity") == "hospital" and n.location.valid():
                pts.append((n.location.lat, n.location.lon))

        def way(self, w):  # noqa: ANN001
            if w.tags.get("amenity") == "hospital":
                locs = [(nd.lat, nd.lon) for nd in w.nodes if nd.location.valid()]
                if locs:
                    pts.append((sum(p[0] for p in locs) / len(locs), sum(p[1] for p in locs) / len(locs)))

    H().apply_file(str(pbf), locations=True)
    dedup: list[tuple[float, float]] = []
    for p in pts:  # drop duplicates within 200 m (node + building outline of the same hospital)
        if all(R.haversine_km(p, q) > 0.2 for q in dedup):
            dedup.append(p)
    return dedup


def osm_timestamp(pbf: Path) -> str | None:
    """Data date of the extract, from its file header."""
    import osmium

    reader = osmium.io.Reader(str(pbf), osmium.osm.osm_entity_bits.NOTHING)
    try:
        return reader.header().get("osmosis_replication_timestamp") or reader.header().get("timestamp") or None
    finally:
        reader.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pbf", type=Path, default=CACHE / "region.osm.pbf")
    ap.add_argument("--osrm", default="http://localhost:18095")
    ap.add_argument("--region", default="Bangkok metropolitan region")
    ap.add_argument("--extract-url", default="https://download.bbbike.org/osm/bbbike/Bangkok/Bangkok.osm.pbf")
    ap.add_argument("--osrm-version", required=True,
                    help="version of the routing engine, recorded for reproducibility (osrm-routed --version)")
    ap.add_argument("--max-pairs", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", type=Path, default=E.PROFILE_DIR / "osm_transfer_roads.json")
    args = ap.parse_args()
    try:
        pts = hospitals(args.pbf)
    except ImportError:
        print("pyosmium is required: pip install -r requirements-data.txt", file=sys.stderr)
        return 2
    print(f"{len(pts)} hospital locations in {args.pbf.name}")
    lo, hi = R.DETOUR_BANDS[0][0], R.DETOUR_BANDS[-1][1]
    candidates = [(a, b) for i, a in enumerate(pts) for b in pts[i + 1:] if lo <= R.haversine_km(a, b) < hi]
    rnd = random.Random(args.seed)
    # stratify so that long routes (few in a metro area) are not crowded out by short ones
    by_band = {band: [c for c in candidates if band[0] <= R.haversine_km(*c) < band[1]] for band in R.DETOUR_BANDS}
    per_band = args.max_pairs // len(by_band)
    sample = [c for band in by_band.values() for c in rnd.sample(band, min(per_band, len(band)))]
    client = OSRMClient(args.osrm)
    pairs, failed = [], 0
    for a, b in sample:
        try:
            r = client.route(a, b)
        except RoutingError:
            failed += 1
            continue
        pairs.append({"straight_km": R.haversine_km(a, b), "road_km": r.distance_km, "duration_min": r.duration_min})
    source = {
        "map_data": "OpenStreetMap",
        "attribution": "© OpenStreetMap contributors",
        "license": "ODbL 1.0 (https://opendatacommons.org/licenses/odbl/); this file holds derived statistics only",
        "extract": {"url": args.extract_url, "file": args.pbf.name,
                    "sha256": hashlib.sha256(args.pbf.read_bytes()).hexdigest(),
                    "osm_data_timestamp": osm_timestamp(args.pbf)},
        "routing_engine": "OSRM (ghcr.io/project-osrm/osrm-backend), car profile, MLD",
        "routing_engine_version": args.osrm_version,
    }
    profile = R.derive_road_profile(pairs, region=args.region, source=source)
    args.out.write_text(json.dumps(profile, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"routed {len(pairs)} pairs ({failed} failed) → {args.out}")
    for b in profile["detour_by_straight_km"]:
        print(f"  detour  straight {b['km'][0]:>4g}-{b['km'][1]:<4g} km  n={b['n']:<4} p10 {b['p10']:.2f}  p50 {b['p50']:.2f}  p90 {b['p90']:.2f}")
    for b in profile["speed_kmh_by_road_km"]:
        print(f"  speed   road     {b['km'][0]:>4g}-{b['km'][1]:<4g} km  n={b['n']:<4} p10 {b['p10']:.0f}  p50 {b['p50']:.0f}  p90 {b['p90']:.0f} km/h")
    print("flagged:", profile["reliability"]["flagged"] or "none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
