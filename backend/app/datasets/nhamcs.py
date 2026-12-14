"""Derive an emergency-CT demand profile from NHAMCS emergency-department public-use records.

NHAMCS (National Hospital Ambulatory Medical Care Survey, CDC/NCHS) is a national probability sample of US
emergency-department visits. Each record is one visit with a survey weight (PATWT). This module turns records
into *aggregate* shares used to shape the synthetic generator; no visit-level data leaves this function.

Pathways are classified by what was scanned (body region, IV contrast, injury), not by final diagnosis: a
final diagnosis undercounts imaging demand (most suspected-PE CTs and code-stroke CTs end with another
diagnosis). The share confirmed by diagnosis is reported alongside, for context.

Pure numpy, so it is testable without pandas; ``scripts/derive_nhamcs_profile.py`` reads the files.
"""

from __future__ import annotations

from datetime import date

import numpy as np

PATHWAYS = ("stroke", "trauma", "pulmonary_embolism", "acute_abdomen")
AGE_BANDS = ("18-29", "30-39", "40-49", "50-59", "60-69", "70-79", "80+")
REGIONS = ("head", "chest", "abdomen", "other")
HIGH_ACUITY = (1, 2)  # IMMEDR: 1 immediate, 2 emergent (ESI-style 5-level triage)

PATHWAY_DEFINITIONS = {
    "trauma": "visit related to injury (INJURY=1), any CT region",
    "acute_abdomen": "no injury; abdomen/pelvis CT (CTAB=1)",
    "pulmonary_embolism": "no injury, no abdomen CT; chest CT with IV contrast (CTCHEST=1, CTCONTRAST=1)",
    "stroke": "no injury; head CT without chest or abdomen CT (CTHEAD=1) — stroke / acute neuro work-up",
    "other": "everything else (e.g. non-contrast chest CT, other regions) — not modelled as an emergency type",
}
# ICD-10-CM first-listed diagnosis prefixes that confirm a pathway (context only, not used for classification)
CONFIRMING_DX = {
    "stroke": ("I60", "I61", "I62", "I63", "G45", "G46"),
    "pulmonary_embolism": ("I26",),
    "acute_abdomen": ("K35", "K36", "K37", "K38", "K56", "K57", "K65", "K80", "K81", "K85", "N20", "R10"),
    "trauma": ("S", "T07", "T14"),
}


def arrival_hour(arrtime: np.ndarray) -> np.ndarray:
    """'HHMM' strings -> hour 0-23; -1 when missing or invalid (NHAMCS codes blanks as -9)."""
    out = np.full(len(arrtime), -1, dtype=int)
    for i, v in enumerate(arrtime):
        s = str(v).strip()
        if len(s) == 4 and s.isdigit() and int(s[:2]) < 24 and int(s[2:]) < 60:
            out[i] = int(s[:2])
    return out


def weekday_monday_first(vdayr: np.ndarray) -> np.ndarray:
    """NHAMCS VDAYR 1=Sunday … 7=Saturday -> 0=Monday … 6=Sunday; -1 when missing."""
    v = np.asarray(vdayr, dtype=int)
    return np.where((v >= 1) & (v <= 7), (v + 5) % 7, -1)


def age_band(age: np.ndarray) -> np.ndarray:
    edges = [30, 40, 50, 60, 70, 80]
    return np.array([AGE_BANDS[int(np.searchsorted(edges, a, side="right"))] for a in np.asarray(age, dtype=int)])


def classify_pathway(injury, head, chest, abdomen, contrast) -> np.ndarray:  # noqa: ANN001
    injury, head, chest, abdomen, contrast = (np.asarray(x) == 1 for x in (injury, head, chest, abdomen, contrast))
    out = np.full(len(injury), "other", dtype=object)
    out[head & ~chest & ~abdomen] = "stroke"
    out[chest & contrast & ~abdomen] = "pulmonary_embolism"
    out[abdomen] = "acute_abdomen"
    out[injury] = "trauma"  # injury takes precedence over region
    return out


def _confirmed(dx: np.ndarray, pathway: str) -> np.ndarray:
    prefixes = CONFIRMING_DX[pathway]
    return np.array([str(d).startswith(prefixes) for d in dx])


def _normalise_mean_one(x: np.ndarray) -> list[float]:
    x = np.asarray(x, dtype=float)
    return [round(float(v), 4) for v in x / x.mean()]


def _circular_smooth(x: np.ndarray, kernel: tuple[float, ...]) -> np.ndarray:
    k = np.asarray(kernel, dtype=float)
    half = len(k) // 2
    return np.array([sum(k[j] * x[(i + j - half) % len(x)] for j in range(len(k))) for i in range(len(x))])


def derive_profile(rec: dict[str, np.ndarray], *, years: list[int], files: list[dict], min_records: int = 30,
                   smoothing: tuple[float, ...] | None = (0.25, 0.5, 0.25)) -> dict:
    """Aggregate shares for adult ED CT visits and the high-acuity (emergency) subset.

    Survey weights are averaged over the pooled years. Cells with fewer than ``min_records`` sample records
    are listed under reliability.flagged (NCHS reliability standard); survey-design variance is not computed.
    """
    n_years = max(1, len(years))
    w = np.asarray(rec["PATWT"], dtype=float) / n_years
    adult = np.asarray(rec["AGE"], dtype=int) >= 18
    ct = adult & (np.asarray(rec["CATSCAN"], dtype=int) == 1)
    em = ct & np.isin(np.asarray(rec["IMMEDR"], dtype=int), HIGH_ACUITY)
    hour = arrival_hour(rec["ARRTIME"])
    wday = weekday_monday_first(rec["VDAYR"])
    path = classify_pathway(rec["INJURY"], rec["CTHEAD"], rec["CTCHEST"], rec["CTAB"], rec["CTCONTRAST"])
    flagged: list[str] = []

    def share(mask: np.ndarray, within: np.ndarray) -> float:
        den = w[within].sum()
        return round(float(w[mask & within].sum() / den), 4) if den > 0 else 0.0

    def check(name: str, n: int) -> int:
        if n < min_records:
            flagged.append(f"{name} (n={n})")
        return int(n)

    # hour of day and weekday of emergency arrivals (weighted), smoothed lightly around the clock
    hourly_w = np.array([w[em & (hour == h)].sum() for h in range(24)])
    hourly_n = [check(f"emergency hour {h:02d}", int((em & (hour == h)).sum())) for h in range(24)]
    if smoothing:
        hourly_w = _circular_smooth(hourly_w, smoothing)
    weekday_w = np.array([w[em & (wday == d)].sum() for d in range(7)])
    weekday_n = [check(f"emergency weekday {d}", int((em & (wday == d)).sum())) for d in range(7)]

    modelled = em & np.isin(path, PATHWAYS)
    type_w = {p: float(w[em & (path == p)].sum()) for p in PATHWAYS}
    type_n = {p: check(f"pathway {p}", int((em & (path == p)).sum())) for p in PATHWAYS}
    total_type = sum(type_w.values()) or 1.0
    confirmed = {p: share(_confirmed(rec["DIAG1"], p), em & (path == p)) for p in PATHWAYS}

    bands = age_band(rec["AGE"])
    age_w = {b: float(w[em & (bands == b)].sum()) for b in AGE_BANDS}
    for b in AGE_BANDS:
        check(f"emergency age {b}", int((em & (bands == b)).sum()))
    age_total = sum(age_w.values()) or 1.0

    arrems = np.asarray(rec["ARREMS"], dtype=int)
    known_arrival = np.isin(arrems, (1, 2))
    contrast = np.asarray(rec["CTCONTRAST"], dtype=int)
    known_contrast = np.isin(contrast, (1, 2))
    head, chest, abd = (np.asarray(rec[k], dtype=int) == 1 for k in ("CTHEAD", "CTCHEST", "CTAB"))
    regions = {"head": head, "chest": chest, "abdomen": abd, "other": ~(head | chest | abd)}

    return {
        "schema": "smartct.synthetic-profile/1",
        "id": f"nhamcs-ed-ct-{min(years)}-{max(years)}" if years else "nhamcs-ed-ct",
        "title": f"US emergency-department CT demand (NHAMCS {min(years)}–{max(years)})" if years else "NHAMCS",
        "generated": date.today().isoformat(),
        "source": {
            "name": "National Hospital Ambulatory Medical Care Survey (NHAMCS), emergency department public-use files",
            "publisher": "CDC / National Center for Health Statistics",
            "url": "https://ftp.cdc.gov/pub/health_statistics/nchs/dataset_documentation/NHAMCS/stata/",
            "documentation": "https://www.cdc.gov/nchs/ahcd/index.htm",
            "years": list(years),
            "files": files,
            "terms": "Public-use files. NCHS data use restrictions apply: statistical analysis only; no attempt to "
                     "identify individuals or facilities and no linkage. Only aggregates are stored here.",
        },
        "derivation": {
            "script": "scripts/derive_nhamcs_profile.py (logic: app/datasets/nhamcs.py)",
            "population": "adult (18+) ED visits with a CT scan ordered or provided (CATSCAN=1)",
            "emergency_subset": "triage immediate or emergent (IMMEDR 1-2); missing or no triage excluded",
            "weights": f"survey visit weight PATWT, averaged over {n_years} pooled year(s)",
            "smoothing": f"circular moving average {list(smoothing)} on hourly arrivals" if smoothing else "none",
        },
        "emergency": {
            "n_records": int(em.sum()),
            "weighted_visits_per_year": round(float(w[em].sum())),
            "hourly_intensity": _normalise_mean_one(hourly_w + 1e-9),
            "hourly_n": hourly_n,
            "weekday_factor": _normalise_mean_one(weekday_w + 1e-9),
            "weekday_order": "Monday first",
            "weekday_n": weekday_n,
            "type_mix": {p: round(type_w[p] / total_type, 4) for p in PATHWAYS},
            "type_n": type_n,
            "other_n": int((em & (path == "other")).sum()),
            "other_share": share(~np.isin(path, PATHWAYS), em),
            "pathway_definitions": PATHWAY_DEFINITIONS,
            "diagnosis_confirmed_share": confirmed,
            "confirming_dx_prefixes": {p: list(v) for p, v in CONFIRMING_DX.items()},
            "age_bands": {b: round(age_w[b] / age_total, 4) for b in AGE_BANDS},
            "ambulance_share": share(arrems == 1, em & known_arrival),
            "modelled_share_of_emergency_ct": share(modelled, em),
        },
        "ed_ct": {
            "n_records": int(ct.sum()),
            "share_of_adult_ed_visits": share(ct, adult),
            "emergency_share_of_ed_ct": share(em, ct),
            "region_share": {r: share(m, ct) for r, m in regions.items()},
            "region_share_note": "share of CT visits that included the region; a visit can include several",
            "contrast_share_by_region": {r: share(contrast == 1, ct & m & known_contrast) for r, m in regions.items()},
            "hourly_intensity": _normalise_mean_one(np.array([w[ct & (hour == h)].sum() for h in range(24)]) + 1e-9),
        },
        "reliability": {
            "min_records_per_cell": min_records,
            "flagged": flagged,
            "note": "Survey-design variance (strata/PSU) not computed; shares are point estimates.",
        },
        "caveats": [
            "US emergency departments, pooled pre-pandemic years; not the deploying hospital or country.",
            "Pathways are inferred from scanned region, contrast and injury flag, not from the clinical indication.",
            "Shapes (time of day, weekday, mix, age) only; daily volumes stay scenario parameters.",
        ],
    }
