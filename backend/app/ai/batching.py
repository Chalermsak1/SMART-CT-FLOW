"""Smart batching: group compatible protocols / preparation needs without breaking priority rules.

Batching is realised by the CP-SAT changeover objective (sequence-dependent setup);
this module explains it: groups, changeovers before vs after, and wait-rule checks.
"""

from __future__ import annotations

from app.core import catalog as C
from app.scheduler.types import Job, MachineState, Solution


def group_key(job: Job) -> str:
    region = C.PROTOCOLS[job.protocol]["body_region"]
    return f"{region}{'+C' if job.contrast else ''}"


def sequence_stats(seq: list[Job], ms: MachineState) -> dict:
    lp, lc = ms.last_protocol, ms.last_contrast
    changeovers, minutes = 0, 0.0
    groups: list[dict] = []
    for j in seq:
        co = C.changeover_min(ms.spec, lp, lc, j.protocol, j.contrast)
        if co > 0:
            changeovers += 1
            minutes += co
        key = group_key(j)
        if groups and groups[-1]["key"] == key:
            groups[-1]["size"] += 1
            groups[-1]["exam_ids"].append(j.exam_id)
        else:
            groups.append({"key": key, "size": 1, "exam_ids": [j.exam_id]})
        lp, lc = j.protocol, j.contrast
    return {"changeovers": changeovers, "changeover_min": round(minutes, 2), "groups": groups,
            "batched_groups": sum(1 for g in groups if g["size"] > 1)}


def compare(jobs: list[Job], machines: dict[str, MachineState], before: dict[str, list[int]], after: Solution,
            now: float) -> dict:
    by_id = {j.exam_id: j for j in jobs}
    out = {"machines": {}, "wait_rule_violations": []}
    tot_b = tot_a = 0.0
    for m, ms in machines.items():
        b = sequence_stats([by_id[k] for k in before.get(m, []) if k in by_id], ms)
        seq_after = after.machine_sequence(m)
        a = sequence_stats([by_id[p.exam_id] for p in seq_after], ms)
        out["machines"][m] = {"before": b, "after": a}
        tot_b += b["changeover_min"]
        tot_a += a["changeover_min"]
    for p in after.placements:
        j = by_id[p.exam_id]
        if p.start - j.release > j.max_wait + 1e-6:
            out["wait_rule_violations"].append({"exam_id": j.exam_id, "label": j.label, "priority": j.priority,
                                                "wait_min": round(p.start - j.release, 1), "max_wait": j.max_wait})
    out["changeover_min_before"] = round(tot_b, 2)
    out["changeover_min_after"] = round(tot_a, 2)
    out["changeover_saved_min"] = round(tot_b - tot_a, 2)
    return out
