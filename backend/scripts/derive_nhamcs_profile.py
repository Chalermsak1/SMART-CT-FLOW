"""Derive app/simulation/profile_data/nhamcs_ed_ct.json from NHAMCS emergency-department public-use files.

    pip install -r requirements-data.txt          # pandas, to read the Stata files
    python scripts/derive_nhamcs_profile.py        # downloads 2016-2019 into backend/.cache/datasets/nhamcs

Only aggregate shares are written. The raw files stay in the cache (git- and docker-ignored).
NCHS data use restrictions apply to the raw files: statistical analysis only, no re-identification, no linkage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import ssl
import sys
import urllib.request
import zipfile
from pathlib import Path

import _bootstrap  # noqa: F401

from app.datasets import nhamcs as N
from app.simulation import empirical as E

BASE_URL = "https://ftp.cdc.gov/pub/health_statistics/nchs/dataset_documentation/NHAMCS/stata/"
FILES = {2016: "ED2016-stata.zip", 2017: "ed2017-stata.zip", 2018: "ED2018-stata.zip", 2019: "ED2019-stata.zip"}
COLUMNS = ["AGE", "CATSCAN", "ARRTIME", "VDAYR", "IMMEDR", "INJURY", "CTHEAD", "CTCHEST", "CTAB", "CTCONTRAST",
           "ARREMS", "DIAG1", "PATWT"]
CACHE = Path(__file__).resolve().parents[1] / ".cache" / "datasets" / "nhamcs"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _tls() -> ssl.SSLContext:
    """Verified TLS; uses certifi's CA bundle when installed (some Python builds lack the system store)."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def fetch(year: int, cache: Path) -> tuple[Path, dict]:
    name = FILES[year]
    zpath = cache / name
    if not zpath.exists():
        print(f"downloading {BASE_URL}{name}")
        with urllib.request.urlopen(BASE_URL + name, context=_tls(), timeout=120) as r:  # noqa: S310 - fixed URL
            zpath.write_bytes(r.read())
    with zipfile.ZipFile(zpath) as z:
        dta = next(n for n in z.namelist() if n.lower().endswith(".dta"))
        out = cache / dta
        if not out.exists():
            z.extract(dta, cache)
    return out, {"year": year, "name": name, "sha256": sha256(zpath), "bytes": zpath.stat().st_size}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--years", type=int, nargs="+", default=sorted(FILES))
    ap.add_argument("--cache", type=Path, default=CACHE)
    ap.add_argument("--out", type=Path, default=E.PROFILE_DIR / "nhamcs_ed_ct.json")
    ap.add_argument("--min-records", type=int, default=30)
    args = ap.parse_args()
    try:
        import numpy as np
        import pandas as pd
    except ImportError:
        print("pandas is required: pip install -r requirements-data.txt", file=sys.stderr)
        return 2
    args.cache.mkdir(parents=True, exist_ok=True)
    frames, files = [], []
    for year in args.years:
        path, meta = fetch(year, args.cache)
        df = pd.read_stata(path, columns=COLUMNS, convert_categoricals=False)
        frames.append(df)
        files.append(meta)
        print(f"{year}: {len(df):,} visits, {int((df.CATSCAN == 1).sum()):,} with CT  ({meta['name']} {meta['sha256'][:12]}…)")
    df = pd.concat(frames, ignore_index=True)
    rec = {c: df[c].to_numpy() for c in COLUMNS}
    rec["ARRTIME"] = np.array([str(v) for v in rec["ARRTIME"]])
    rec["DIAG1"] = np.array([str(v) for v in rec["DIAG1"]])
    profile = N.derive_profile(rec, years=args.years, files=files, min_records=args.min_records)
    errors = E.validate_profile(profile)
    if errors:
        print("derived profile is invalid: " + "; ".join(errors), file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(profile, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    em = profile["emergency"]
    print(f"\nwrote {args.out}  ({em['n_records']:,} high-acuity adult CT visits; "
          f"≈{em['weighted_visits_per_year']:,} per year nationally)")
    print("emergency type mix (vs built-in assumption):")
    from app.simulation.synthetic import BUILTIN_EMERGENCY_MIX
    for k, v in em["type_mix"].items():
        print(f"  {k:<20} {v:6.1%}   built-in {BUILTIN_EMERGENCY_MIX[k]:5.0%}   n={em['type_n'][k]:,}"
              f"   confirmed by diagnosis {em['diagnosis_confirmed_share'][k]:5.1%}")
    print(f"  not modelled (other)  {em['other_share']:6.1%}")
    print("hour-of-day intensity:", " ".join(f"{h:02d}:{v:.2f}" for h, v in enumerate(em["hourly_intensity"])))
    print("weekday factor (Mon→Sun):", em["weekday_factor"])
    print("age bands:", em["age_bands"])
    print("flagged cells (<min records):", profile["reliability"]["flagged"] or "none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
