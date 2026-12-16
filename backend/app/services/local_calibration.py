"""Tune the room-time baseline with a department's own past room times (a CSV export), checked on later data.

A department exports past CT room times (room-in to room-out) from its RIS/HIS, without identifiers, and uploads
them. The file is split by date: the earlier 70% fits a per-protocol median factor (shrunk towards 1, clamped to
0.8–1.25, the same rule as live recalibration) and conformal P80/P90 spread factors; the later 30% checks them,
against the model as it predicts today. Nothing changes until an authorised user applies the result. An applied
import becomes the starting point that live recalibration refines as the department's own sessions complete.

Privacy: columns that look like identifiers (HN, names, national ID, phone, address, birth date, accession) are
refused before any row is read, and only aggregates are kept (factors, counts, error metrics), never the rows.

Models: the transparent baseline is always tuned (it is what live recalibration starts from). If a trained quantile
model is in use, the check is made against that model and the same kind of per-protocol factor and spread is
fitted on top of its own calibration; that adjustment belongs to that model version and is re-applied whenever it is
activated. A model trained later is not tuned by an earlier import, since the rows are not kept to re-fit it.
"""

from __future__ import annotations

import csv
import io
import math
import re
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.ai.duration import (
    BaselineDurationModel,
    DurationInput,
    QuantileGBMDurationModel,
    baseline_spread,
    conformal_factors,
    encode,
    reference_room,
)
from app.core import catalog as C
from app.core.errors import ValidationFailed
from app.models import ModelVersion, User
from app.services.audit import audit

NAME = "duration_import"
MIN_ROWS, MAX_ROWS = 40, 20_000
FIT_SHARE = 0.7
ROOM_RANGE = (2.0, 180.0)  # minutes: outside this, a row is treated as a data error
MIN_SAMPLES, SHRINK, MIN_SPREAD = 5, 10.0, 30  # as in live recalibration

REQUIRED = ("date", "protocol", "contrast", "room_minutes")
OPTIONAL = ("time", "machine", "category", "mobility", "weight_kg")
ALIASES = {"room_min": "room_minutes", "room_time": "room_minutes", "room_time_min": "room_minutes",
           "duration_min": "room_minutes", "minutes": "room_minutes", "exam_date": "date", "study_date": "date",
           "start_time": "time", "room_in": "time", "scanner": "machine", "room": "machine", "patient_type": "category",
           "weight": "weight_kg", "iv_contrast": "contrast"}
# Header names (after normalisation) that identify a person or an encounter. Refused, never read.
IDENTIFIERS = {"hn", "mrn", "an", "vn", "patient_id", "patientid", "pid", "cid", "national_id", "citizen_id",
               "id_card", "idcard", "passport", "accession", "accession_number", "accession_no", "study_uid",
               "email", "dob", "birthdate", "birth_date", "date_of_birth"}
IDENTIFIER_PARTS = ("name", "phone", "mobile_no", "telephone", "address", "birth", "national", "citizen", "passport",
                    "e_mail", "line_id")

PROTOCOLS = {"brain": "brain", "head": "brain", "ct_brain": "brain", "ct_head": "brain", "brain_nc": "brain",
             "chest": "chest", "thorax": "chest", "ct_chest": "chest", "lung": "chest",
             "abdomen": "abdomen", "abd": "abdomen", "abdomen_pelvis": "abdomen", "abd_pelvis": "abdomen",
             "ct_abdomen": "abdomen", "ct_abdomen_pelvis": "abdomen", "whole_abdomen": "abdomen", "kub": "abdomen",
             "cta": "cta", "angio": "cta", "angiography": "cta", "ct_angiography": "cta", "ct_angio": "cta",
             "cta_brain": "cta", "cta_chest": "cta", "ctpa": "cta"}
YES = {"yes", "y", "true", "1", "with", "with_contrast", "+c", "c+", "contrast", "iv", "enhanced", "มี"}
NO = {"no", "n", "false", "0", "without", "without_contrast", "nc", "non_contrast", "plain", "-c", "none", "ไม่มี"}
CATEGORIES = {"opd": "OPD", "ipd": "IPD", "icu": "ICU", "er": "ER", "ed": "ER", "emergency": "ER", "transfer": "TRANSFER",
              "refer": "TRANSFER"}
MOBILITY = {"ambulatory": "ambulatory", "walk": "ambulatory", "walking": "ambulatory", "wheelchair": "wheelchair",
            "stretcher": "stretcher", "bed": "stretcher", "trolley": "stretcher", "icu": "icu", "ventilated": "icu"}


class ImportRefused(ValidationFailed):
    """The file cannot be used as it is; the message says what to change."""


@dataclass
class Row:
    when: datetime
    x: DurationInput
    y: float


def _key(s: str) -> str:
    return re.sub(r"[^0-9a-z+ก-๙]+", "_", s.strip().lower()).strip("_")


def _word(s: str) -> str:
    return re.sub(r"[\s/\-]+", "_", s.strip().lower())


def _date(s: str) -> datetime | None:
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            d = datetime.strptime(s, fmt)
        except ValueError:
            continue
        if d.year > 2400:  # Buddhist Era (Thai): 2569 = 2026
            d = d.replace(year=d.year - 543)
        return d
    return None


def _time(s: str) -> timedelta:
    m = re.fullmatch(r"(\d{1,2})[:.](\d{2})(?::\d{2})?", s.strip())
    return timedelta(hours=int(m.group(1)), minutes=int(m.group(2))) if m and int(m.group(1)) < 24 else timedelta(0)


def _machine(s: str) -> str | None:
    """CT-1, ct1, "2", CT-3 ... -> the room id, if the department has that room (otherwise the column is ignored)."""
    m = re.fullmatch(r"(?:ct_?)?([0-9a-z]{1,5})", _key(s)) if s else None
    mid = f"CT-{m.group(1).upper()}" if m else None
    return mid if mid and reference_room(mid) else None


def _protocol(s: str) -> str | None:
    w = _word(s).replace("+c", "").replace("_with_contrast", "").strip("_")
    if w in PROTOCOLS:
        return PROTOCOLS[w]
    for key, code in (("angio", "cta"), ("cta", "cta"), ("abd", "abdomen"), ("chest", "chest"), ("thorax", "chest"),
                      ("brain", "brain"), ("head", "brain")):
        if key in w.split("_") or w.startswith(key):
            return code
    return None


def parse(text: str) -> tuple[list[Row], dict[str, int], list[str]]:
    """Read the CSV: (usable rows sorted by date and time, skipped rows by reason, ignored column names)."""
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    try:
        header = next(reader)
    except StopIteration:
        raise ImportRefused("The file is empty") from None
    keys = [ALIASES.get(_key(h), _key(h)) for h in header]
    flagged = [k for k in keys if k in IDENTIFIERS or any(p in k for p in IDENTIFIER_PARTS)]
    if flagged:
        raise ImportRefused(f"Remove identifying columns before uploading: {', '.join(flagged)}. The import needs "
                            f"only {', '.join(REQUIRED)} (optional: {', '.join(OPTIONAL)}); no patient identifiers.")
    missing = [k for k in REQUIRED if k not in keys]
    if missing:
        raise ImportRefused(f"Missing columns: {', '.join(missing)}. Download the template for the expected layout.")
    col = {k: i for i, k in enumerate(keys) if k in REQUIRED + OPTIONAL}
    ignored = [k for k in keys if k not in col and k]
    rows: list[Row] = []
    skipped: dict[str, int] = {}

    def skip(reason: str) -> None:
        skipped[reason] = skipped.get(reason, 0) + 1

    for n, rec in enumerate(reader):
        if n >= MAX_ROWS:
            raise ImportRefused(f"At most {MAX_ROWS} rows per import")
        if not any(c.strip() for c in rec):
            continue
        cells = dict.fromkeys(REQUIRED + OPTIONAL, "") | {k: rec[i].strip() for k, i in col.items() if i < len(rec)}
        day = _date(cells["date"])
        if day is None:
            skip("date")
            continue
        proto = _protocol(cells["protocol"])
        if proto is None:
            skip("protocol")
            continue
        cw = _word(cells["contrast"])
        if cw not in YES and cw not in NO:
            skip("contrast")
            continue
        try:
            y = float(cells["room_minutes"].replace(",", "."))
        except ValueError:
            skip("room_minutes")
            continue
        if not (ROOM_RANGE[0] <= y <= ROOM_RANGE[1]) or math.isnan(y):
            skip("room_minutes")
            continue
        try:
            weight = float(cells["weight_kg"]) if cells["weight_kg"] else None
        except ValueError:
            weight = None
        category = CATEGORIES.get(_word(cells["category"]), "OPD")
        mobility = MOBILITY.get(_word(cells["mobility"]), "icu" if category == "ICU" else "ambulatory")
        x = DurationInput(protocol=proto, contrast=cw in YES, mobility=mobility, category=category,
                          machine_id=_machine(cells["machine"]), weight_kg=weight)
        rows.append(Row(day + _time(cells["time"]) + timedelta(microseconds=n), x, y))
    rows.sort(key=lambda r: r.when)
    return rows, skipped, ignored


def _scores(q: np.ndarray, rows: list[Row]) -> dict:
    """Error metrics of P50/P80/P90 predictions (columns of q) against the rows' room times."""
    y = np.array([r.y for r in rows])
    return {"n": len(rows), "mae_min": round(float(np.mean(np.abs(y - q[:, 0]))), 2),
            "bias_min": round(float(np.mean(y - q[:, 0])), 2),
            "p80_coverage": round(float(np.mean(y <= q[:, 1])), 3),
            "p90_coverage": round(float(np.mean(y <= q[:, 2])), 3)}


def _metrics(model: BaselineDurationModel, rows: list[Row]) -> dict:
    return _scores(np.array([[p.p50, p.p80, p.p90] for p in (model.predict(r.x) for r in rows)]), rows)


def _protocol_factors(by_proto: dict[str, list[float]], hold: list[Row]) -> tuple[dict[str, float], dict]:
    factors, per = {}, {}
    for proto, ratios in sorted(by_proto.items()):
        n, med = len(ratios), statistics.median(ratios)
        f = max(0.8, min(1.25, 1 + (med - 1) * n / (n + SHRINK))) if n >= MIN_SAMPLES else 1.0
        if n >= MIN_SAMPLES:
            factors[proto] = round(f, 4)
        per[proto] = {"n_fit": n, "median_ratio": round(med, 3), "factor": round(f, 3),
                      "n_holdout": sum(1 for r in hold if r.x.protocol == proto)}
    return factors, per


def _fit_trained(model: QuantileGBMDurationModel, fit: list[Row], hold: list[Row]) -> dict:
    """The same per-protocol factor and conformal spread, fitted against a trained model's own calibrated
    quantiles (without any earlier local adjustment, so re-checking the same file gives the same result)."""
    xf = np.array([encode(r.x) for r in fit], dtype=float)
    raw = model._calibrated(xf)
    by_proto: dict[str, list[float]] = {}
    for r, p50 in zip(fit, raw[:, 0], strict=True):
        by_proto.setdefault(r.x.protocol, []).append(r.y / max(float(p50), 0.5))
    factors, per = _protocol_factors(by_proto, hold)
    spread: dict[float, float] = {}
    if len(fit) >= MIN_SPREAD:
        c = conformal_factors(raw * model.local_scale(xf, factors, {}), np.array([r.y for r in fit]))
        spread = {q: min(1.6, max(0.8, c[q])) for q in (0.8, 0.9)}

    def predict(rows: list[Row], tuned: bool) -> np.ndarray:
        x = np.array([encode(r.x) for r in rows], dtype=float)
        q = model._calibrated(x) * model.local_scale(x, factors, spread) if tuned else model._raw(x)
        return np.sort(np.maximum(q, 0.5), axis=1)

    current, imported = _scores(predict(hold, False), hold), _scores(predict(hold, True), hold)
    for proto, d in per.items():
        sub = [r for r in hold if r.x.protocol == proto]
        if sub:
            d["holdout_mae_current"] = _scores(predict(sub, False), sub)["mae_min"]
            d["holdout_mae_imported"] = _scores(predict(sub, True), sub)["mae_min"]
    return {"factors": factors, "spread": spread, "per_protocol": per, "current": current, "imported": imported}


def _prior(base: BaselineDurationModel) -> BaselineDurationModel:
    return BaselineDurationModel(base.specs, calibration={}, history_weight=base.history_weight,
                                 model_sigma=base.model_sigma)


def preview(text: str) -> dict:
    """Fit on the earlier 70% and check on the later 30%. Nothing is saved."""
    from app.services.predictions import registry

    rows, skipped, ignored = parse(text)
    if len(rows) < MIN_ROWS:
        raise ImportRefused(f"Need at least {MIN_ROWS} usable rows; found {len(rows)}"
                            f"{' (skipped: ' + ', '.join(f'{k} {v}' for k, v in skipped.items()) + ')' if skipped else ''}")
    n_fit = int(len(rows) * FIT_SHARE)
    fit, hold = rows[:n_fit], rows[n_fit:]
    base = registry.baseline
    prior = _prior(base)
    by_proto: dict[str, list[float]] = {}
    for r in fit:
        by_proto.setdefault(r.x.protocol, []).append(r.y / prior.predict(r.x).p50)
    factors, per = _protocol_factors(by_proto, hold)
    calibrated = BaselineDurationModel(base.specs, calibration=factors, history_weight=base.history_weight,
                                       model_sigma=base.model_sigma)
    spread = baseline_spread(calibrated, [r.x for r in fit], [r.y for r in fit]) if len(fit) >= MIN_SPREAD else {}
    tuned = BaselineDurationModel(base.specs, calibration=factors, spread=spread, history_weight=base.history_weight,
                                  model_sigma=base.model_sigma)
    current, imported = _metrics(base, hold), _metrics(tuned, hold)
    for proto, d in per.items():
        sub = [r for r in hold if r.x.protocol == proto]
        if sub:
            d["holdout_mae_current"], d["holdout_mae_imported"] = _metrics(base, sub)["mae_min"], _metrics(tuned, sub)["mae_min"]
    # P90 coverage on n held-out rows is itself uncertain (SE ≈ √(0.09/n)): within two SEs of 90%, or no further
    # from it than today, counts as holding its target.
    baseline = {"factors": factors, "spread": {f"p{int(q * 100)}": round(v, 4) for q, v in sorted(spread.items())}}
    model: dict = {"kind": "baseline"}
    trained = registry.active if isinstance(registry.active, QuantileGBMDurationModel) else None
    if trained is not None:
        t = _fit_trained(trained, fit, hold)
        factors, spread, per, current, imported = t["factors"], t["spread"], t["per_protocol"], t["current"], t["imported"]
        model = {"kind": "trained", "version_id": registry.active_version_id, "label": trained.label}
    tol = round(2 * math.sqrt(0.09 / len(hold)), 3)
    better = imported["mae_min"] < current["mae_min"] and \
        abs(imported["p90_coverage"] - 0.9) <= max(tol, abs(current["p90_coverage"] - 0.9))
    return {
        "model": model,
        "baseline": baseline,
        "rows": {"read": len(rows) + sum(skipped.values()), "used": len(rows), "skipped": skipped},
        "ignored_columns": ignored,
        "split": {"fit": len(fit), "holdout": len(hold), "first": fit[0].when.date().isoformat(),
                  "fit_until": fit[-1].when.date().isoformat(),
                  "holdout_from": hold[0].when.date().isoformat(), "last": hold[-1].when.date().isoformat()},
        "factors": factors, "spread": {f"p{int(q * 100)}": round(v, 4) for q, v in sorted(spread.items())},
        "per_protocol": per, "holdout": {"current": current, "imported": imported},
        "better_on_holdout": better, "p90_tolerance": tol, "applied": False,
        "note": "Checked on the later 30% of your data, which the fit did not see, against the model in use"
                + (f" (the trained model {model['label']}); applying tunes it and the baseline." if trained is not None
                   else " (the baseline). A trained model activated later is not tuned by this import."),
    }


def active(db: Session) -> ModelVersion | None:
    return db.scalars(select(ModelVersion).where(ModelVersion.name == NAME, ModelVersion.is_active.is_(True))
                      .order_by(ModelVersion.id.desc())).first()


def prior_calibration(db: Session) -> tuple[dict[str, float], dict[float, float], ModelVersion | None]:
    """The applied import's factors and spread: the starting point of live recalibration (empty if none)."""
    mv = active(db)
    if mv is None:
        return {}, {}, None
    return dict(mv.params.get("factors", {})), {float(q): f for q, f in mv.params.get("spread", {}).items()}, mv


def summary(mv: ModelVersion | None) -> dict | None:
    from app.services.predictions import registry

    if mv is None:
        return None
    t = mv.params.get("trained")
    tuned = [{"kind": "baseline"}] + ([{"kind": "trained", "version_id": t["version_id"]}] if t else [])
    in_use = registry.active_version_id
    return {"version_id": mv.id, "version": mv.version, "applied_at": mv.trained_at.isoformat(),
            "rows": mv.n_train + mv.n_test, "fit": mv.n_train, "holdout": mv.n_test, "note": mv.notes,
            "factors": t["factors"] if t else mv.params.get("factors", {}),
            "date_range": mv.params.get("date_range"), "holdout_check": mv.metrics.get("holdout"),
            "checked_against": mv.params.get("model", {"kind": "baseline"}), "tuned_models": tuned,
            "active_model_tuned": in_use is None or bool(t and t["version_id"] == in_use)}


def apply(db: Session, text: str, *, user: User, note: str | None) -> dict:
    """Store the fit as the active import (replacing any earlier one) and recalibrate the live baseline from it."""
    from app.services.predictions import recalibrate

    rep = preview(text)
    n = db.scalars(select(ModelVersion.id).where(ModelVersion.name == NAME)).all()
    db.execute(update(ModelVersion).where(ModelVersion.name == NAME).values(is_active=False))
    mv = ModelVersion(name=NAME, version=f"import-{len(n) + 1}", algorithm="per-protocol median + conformal (local data)",
                      is_active=True, n_train=rep["split"]["fit"], n_test=rep["split"]["holdout"],
                      metrics={"holdout": rep["holdout"], "per_protocol": rep["per_protocol"],
                               "better_on_holdout": rep["better_on_holdout"], "rows": rep["rows"]},
                      params={"factors": rep["baseline"]["factors"], "spread": _stored(rep["baseline"]["spread"]),
                              "date_range": [rep["split"]["first"], rep["split"]["last"]], "model": rep["model"],
                              **({"trained": {"version_id": rep["model"]["version_id"], "factors": rep["factors"],
                                              "spread": _stored(rep["spread"])}}
                                 if rep["model"]["kind"] == "trained" else {})},
                      created_by=user.id, notes=(note or None) and note[:300])
    db.add(mv)
    db.flush()
    audit(db, user=user, action="model.import_calibration", entity_type="model", entity_id=mv.id,
          detail={"rows": rep["rows"], "model": rep["model"], "factors": rep["factors"], "holdout": rep["holdout"]})
    recalibrate(db)
    sync_active_model(db)
    return {**rep, "applied": True, "version_id": mv.id, "version": mv.version}


def _stored(spread: dict[str, float]) -> dict[str, float]:
    return {str(int(k[1:]) / 100): v for k, v in spread.items()}  # "p80" -> "0.8" (JSON keys)


def sync_active_model(db: Session) -> None:
    """Give the trained model in use the active import's adjustment if the import was fitted against that very
    version, and clear it otherwise. Called on apply/remove, on activation and at start-up."""
    from app.services.predictions import registry

    model = registry.active
    if not isinstance(model, QuantileGBMDurationModel):
        return
    mv = active(db)
    t = mv.params.get("trained") if mv is not None else None
    if t and t.get("version_id") == registry.active_version_id:
        model.set_local(t["factors"], {float(q): f for q, f in t["spread"].items()})
    else:
        model.set_local({}, {})


def remove(db: Session, *, user: User) -> bool:
    from app.services.predictions import recalibrate

    mv = active(db)
    if mv is None:
        return False
    mv.is_active = False
    audit(db, user=user, action="model.remove_import", entity_type="model", entity_id=mv.id)
    db.flush()
    recalibrate(db)
    sync_active_model(db)
    return True


# --- Template and synthetic example ------------------------------------------------------------------------------
TEMPLATE = ("date,time,protocol,contrast,room_minutes,machine,category,mobility,weight_kg\n"
            "2026-11-02,08:10,brain,no,8.5,CT-1,OPD,ambulatory,62\n"
            "2026-11-02,08:25,abdomen,yes,17.0,CT-2,IPD,wheelchair,\n")
# Built into the synthetic example so a preview has something to find: this made-up department's abdomen rooms run
# 15% longer and brain rooms 10% shorter than the model's prior.
SAMPLE_DEVIATION = {"brain": 0.90, "chest": 1.00, "abdomen": 1.15, "cta": 1.05}


def sample_csv(rows: int = 400, seed: int = 11) -> str:
    """A synthetic past-room-times export (made-up department, no real patients) in the template layout."""
    rng = np.random.default_rng(seed)
    prior = BaselineDurationModel(C.default_machine_specs())
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(TEMPLATE.splitlines()[0].split(","))
    day, k = datetime(2026, 10, 5), 0
    for _ in range(rows):
        if k == 20:
            day, k = day + timedelta(days=3 if day.weekday() == 4 else 1), 0
        proto = str(rng.choice(["brain", "chest", "abdomen", "cta"], p=[0.35, 0.25, 0.3, 0.1]))
        contrast = bool(rng.random() < {"brain": 0.2, "chest": 0.5, "abdomen": 0.85, "cta": 1.0}[proto])
        cat = str(rng.choice(["OPD", "IPD", "ER", "ICU"], p=[0.55, 0.3, 0.1, 0.05]))
        mob = {"OPD": "ambulatory" if rng.random() < 0.8 else "wheelchair",
               "IPD": "wheelchair" if rng.random() < 0.5 else "stretcher", "ER": "stretcher", "ICU": "icu"}[cat]
        machine = "CT-1" if cat == "OPD" and proto in ("brain", "chest") else "CT-2"
        x = DurationInput(protocol=proto, contrast=contrast, mobility=mob, category=cat, machine_id=machine)
        p = prior.predict(x)
        sigma = math.log(p.p90 / p.p50) / 1.2816
        y = min(120.0, max(3.0, p.p50 * SAMPLE_DEVIATION[proto] * math.exp(rng.normal(0, sigma))))
        t = 8 * 60 + k * 30 + int(rng.integers(0, 10))
        w.writerow([day.date().isoformat(), f"{t // 60:02d}:{t % 60:02d}", proto, "yes" if contrast else "no",
                    f"{y:.1f}", machine, cat, mob, ""])
        k += 1
    return out.getvalue()
