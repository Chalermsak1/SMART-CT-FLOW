"""Bottleneck analysis of an external event log (XES or CSV) — tests the import path a RIS/HIS export would take.

    python scripts/mine_event_log.py --sepsis              # 4TU "Sepsis Cases" real (anonymised) hospital log
    python scripts/mine_event_log.py --xes my_ris.xes.gz --stage "scan:Order to scan:Ordered>Scan start:60"
    python scripts/mine_event_log.py --csv ris.csv --case accession --activity step --time ts --stage ...

A stage is ``id:label:START ACTIVITY>END ACTIVITY:target minutes``. Logs are analysed in memory, never stored.
"""

from __future__ import annotations

import argparse
import hashlib
import ssl
import sys
import urllib.request
from pathlib import Path

import _bootstrap  # noqa: F401

from app.integrations import eventlog as L

CACHE = Path(__file__).resolve().parents[1] / ".cache" / "datasets" / "sepsis"
SEPSIS = {
    "url": "https://data.4tu.nl/file/33632f3c-5c48-40cf-8d8f-2db57f5a6ce7/643dccf2-985a-459e-835c-a82bce1c0339",
    "md5": "b5671166ac71eb20680d3c74616c43d2",
    "doi": "10.4121/uuid:915d2bfb-7e84-49ad-a286-dc35f063a460",
    "terms": "4TU.ResearchData general terms of use; cite Mannhardt (2016). Not redistributed here.",
}
# Targets: Surviving Sepsis Campaign hour-1 bundle (lactate, antibiotics, fluids within 60 min of recognition);
# the triage target is illustrative. Measured from ER registration, i.e. an upper bound on time from recognition.
SEPSIS_STAGES = [
    L.StageSpec("triage", "Registration → triage", "ER Registration", "ER Triage", 15.0),
    L.StageSpec("lactate", "Registration → lactic acid result", "ER Registration", "LacticAcid", 60.0),
    L.StageSpec("antibiotics", "Registration → IV antibiotics", "ER Registration", "IV Antibiotics", 60.0),
    L.StageSpec("fluids", "Registration → IV fluids", "ER Registration", "IV Liquid", 60.0),
]


def _tls() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def fetch_sepsis() -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / "sepsis.xes.gz"
    if not path.exists():
        print(f"downloading Sepsis Cases event log (doi:{SEPSIS['doi']})")
        with urllib.request.urlopen(SEPSIS["url"], context=_tls(), timeout=120) as r:  # noqa: S310 - fixed URL
            path.write_bytes(r.read())
    digest = hashlib.md5(path.read_bytes()).hexdigest()  # noqa: S324 - integrity check against the published MD5
    if digest != SEPSIS["md5"]:
        raise SystemExit(f"checksum mismatch for {path}: {digest} != {SEPSIS['md5']}")
    return path


def parse_stage(text: str) -> L.StageSpec:
    try:
        sid, label, span, target = text.split(":")
        start, end = span.split(">")
        return L.StageSpec(sid, label, start.strip(), end.strip(), float(target))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"stage must be id:label:START>END:minutes, got {text!r}") from exc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--sepsis", action="store_true", help="download and analyse the 4TU Sepsis Cases log")
    src.add_argument("--xes", type=Path)
    src.add_argument("--csv", type=Path)
    ap.add_argument("--case"), ap.add_argument("--activity"), ap.add_argument("--time")
    ap.add_argument("--stage", type=parse_stage, action="append", default=[])
    ap.add_argument("--top", type=int, default=5)
    args = ap.parse_args()

    if args.sepsis:
        log, stages = L.read_xes(fetch_sepsis()), args.stage or SEPSIS_STAGES
        print(f"source: 4TU Sepsis Cases (doi:{SEPSIS['doi']}); {SEPSIS['terms']}")
    elif args.xes:
        log, stages = L.read_xes(args.xes), args.stage
    else:
        if not (args.case and args.activity and args.time):
            ap.error("--csv needs --case, --activity and --time column names")
        log, stages = L.read_csv(args.csv, case=args.case, activity=args.activity, timestamp=args.time), args.stage

    d = L.discover(log, top=args.top)
    print(f"{d['cases']:,} cases, {d['events']:,} events, {len(d['activities'])} activities"
          f" ({log.skipped_no_time} events without a timestamp skipped)")
    print("most frequent activities:", ", ".join(f"{a} {n:,}" for a, n in list(d["activities"].items())[:8]))
    print(f"top {args.top} variants (of {len({tuple(e.activity for e in v) for v in log.by_case.values()}):,}):")
    for v in d["variants"]:
        path = " → ".join(v["path"][:7]) + (" → …" if len(v["path"]) > 7 else "")
        print(f"  {v['share']:6.1%}  {path}")
    print("busiest transitions (median minutes):")
    for e in d["directly_follows"][:8]:
        print(f"  {e['count']:>5}×  {e['from']} → {e['to']}  {e['median_min']:.1f}")
    if not stages:
        return 0
    out = L.mine_stages(log, stages)
    print(f"\nstages (score = max(mean, 0.75·P90) / target; bottleneck = worst stage over target):")
    print(f"  {'stage':<34} {'n':>5} {'open':>5} {'P50':>8} {'mean':>8} {'P90':>9} {'target':>7} {'score':>6}")
    for s in out["stages"]:
        if s["n"] == 0:
            print(f"  {s['label']:<34} {0:>5} {s['incomplete']:>5}   (no complete cases)")
            continue
        flag = "  ← bottleneck" if s["bottleneck"] else ""
        print(f"  {s['label']:<34} {s['n']:>5} {s['incomplete']:>5} {s['p50']:>8.1f} {s['mean']:>8.1f} {s['p90']:>9.1f}"
              f" {s['target']:>7.0f} {s['score']:>6.2f}{flag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
