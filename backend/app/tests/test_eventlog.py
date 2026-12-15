"""Event-log import (XES / CSV) and stage mining — the path a hospital's RIS/HIS export would take."""

from __future__ import annotations

import gzip

import pytest

from app.integrations import eventlog as L

XES = """<?xml version="1.0" encoding="UTF-8" ?>
<log xes.version="1.0" xmlns="http://www.xes-standard.org/">
  <global scope="event"><string key="concept:name" value="DEFAULT"/></global>
  <int key="meta_concept:named_events_total" value="9"><int key="CRP" value="2"/></int>
  <trace>
    <string key="concept:name" value="A"/>
    <event><string key="concept:name" value="ER Triage"/><date key="time:timestamp" value="2014-10-22T11:27:00.000+02:00"/></event>
    <event><string key="concept:name" value="ER Registration"/><date key="time:timestamp" value="2014-10-22T11:15:00.000+02:00"/>
      <string key="org:group" value="A"/></event>
    <event><string key="concept:name" value="IV Antibiotics"/><date key="time:timestamp" value="2014-10-22T12:45:00.000+02:00"/></event>
    <event><string key="concept:name" value="No time"/></event>
  </trace>
  <trace>
    <string key="concept:name" value="B"/>
    <event><string key="concept:name" value="ER Registration"/><string key="lifecycle:transition" value="start"/>
      <date key="time:timestamp" value="2014-11-01T23:50:00.000+01:00"/></event>
    <event><string key="concept:name" value="ER Registration"/><string key="lifecycle:transition" value="complete"/>
      <date key="time:timestamp" value="2014-11-01T23:55:00.000+01:00"/></event>
    <event><string key="concept:name" value="ER Triage"/><date key="time:timestamp" value="2014-11-02T00:20:00.000+01:00"/></event>
  </trace>
  <trace>
    <string key="concept:name" value="C"/>
    <event><string key="concept:name" value="ER Registration"/><date key="time:timestamp" value="2014-12-01T08:00:00.000+01:00"/></event>
  </trace>
</log>"""

STAGES = [L.StageSpec("triage", "Registration → triage", "ER Registration", "ER Triage", 15.0),
          L.StageSpec("antibiotics", "Registration → antibiotics", "ER Registration", "IV Antibiotics", 60.0)]


def test_xes_reader_keeps_cases_activities_and_times(tmp_path):
    log = L.read_xes(XES.encode())
    assert log.cases == 3 and log.skipped_no_time == 1
    a = [e for e in log.events if e.case_id == "A"]
    assert [e.activity for e in a] == ["ER Registration", "ER Triage", "IV Antibiotics"]  # sorted by time
    assert next(e for e in a if e.activity == "ER Registration").resource == "A"
    gz = tmp_path / "log.xes.gz"
    gz.write_bytes(gzip.compress(XES.encode()))
    assert len(L.read_xes(gz).events) == len(log.events)


def test_csv_reader_maps_columns(tmp_path):
    p = tmp_path / "ris.csv"
    p.write_text("accession,step,when\nX1,ordered,2026-01-05T08:00:00\nX1,scan_start,2026-01-05T09:10:00\n"
                 "X2,ordered,2026-01-05 08:30\nX2,scan_start,\n")
    log = L.read_csv(p, case="accession", activity="step", timestamp="when")
    assert log.cases == 2 and len(log.events) == 3 and log.skipped_no_time == 1


def test_stage_mining_measures_time_between_mapped_activities():
    out = L.mine_stages(L.read_xes(XES.encode()), STAGES)
    tri = next(s for s in out["stages"] if s["id"] == "triage")
    # A: 12 min; B: from the first registration event (start 23:50) to triage 00:20 across midnight = 30 min
    assert tri["n"] == 2 and tri["mean"] == pytest.approx(21.0) and tri["incomplete"] == 1  # C never triaged
    anti = next(s for s in out["stages"] if s["id"] == "antibiotics")
    assert anti["n"] == 1 and anti["p50"] == pytest.approx(90.0)
    assert out["bottleneck"] == "antibiotics" and out["cases"] == 3


def test_discovery_reports_variants_and_directly_follows_times():
    d = L.discover(L.read_xes(XES.encode()), top=5)
    assert d["activities"]["ER Registration"] == 4 and d["cases"] == 3
    assert d["variants"][0]["count"] == 1 and len(d["variants"]) == 3
    edge = next(e for e in d["directly_follows"] if e["from"] == "ER Registration" and e["to"] == "ER Triage")
    assert edge["count"] == 2 and edge["median_min"] == pytest.approx((12 + 25) / 2)


def test_live_process_mining_output_is_unchanged_by_the_shared_scoring(day, db):
    from app.services import analytics as A
    from app.services.clock import sim_now

    now = sim_now(db)
    out = A.process_mining(A.load_day(db, now), now)
    got = [(s["id"], s["n"], s["mean"], s["p50"], s["p90"], s["score"], s["bottleneck"]) for s in out["stages"]]
    # Pinned on the seeded day's plan, so planner changes move it while the scoring code stays the same. Re-pinned
    # when the planner stopped holding a room idle for a late-ready transfer, and again when the day plan began
    # turning spare hours into slack (pack_day: P50 x 1.25 here instead of x 1.08, so fewer patients by 10:00).
    assert out["patients"] == 23 and out["bottleneck"] == "pre_scan_check"
    assert got == [("pre_scan_check", 23, 6.3, 4.63, 15.12, 1.134, True), ("prep_bay", 19, 5.61, 4.07, 12.71, 0.795, False),
                   ("positioning", 20, 3.2, 2.87, 5.5, 0.826, False), ("scan", 20, 3.91, 3.51, 6.12, 0.655, False),
                   ("turnover", 20, 2.96, 2.38, 3.91, 0.592, False)]


SEPSIS = __import__("pathlib").Path(__file__).resolve().parents[2] / ".cache" / "datasets" / "sepsis" / "sepsis.xes.gz"


@pytest.mark.skipif(not SEPSIS.exists(), reason="run scripts/mine_event_log.py --sepsis once to download the 4TU log")
def test_real_sepsis_log_is_read_completely():
    """The 4TU log's own header counts 15,214 named events; the readme describes ~1,000 cases and 16 activities."""
    log = L.read_xes(SEPSIS)
    assert (log.cases, len(log.events), log.skipped_no_time) == (1050, 15214, 0)
    assert len({e.activity for e in log.events}) == 16
    out = L.mine_stages(log, [L.StageSpec("triage", "t", "ER Registration", "ER Triage", 15.0)])
    assert out["stages"][0]["n"] + out["stages"][0]["incomplete"] == 1050  # every case starts with registration
