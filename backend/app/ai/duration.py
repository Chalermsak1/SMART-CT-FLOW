"""Room-occupancy duration prediction (P50 / P80 / P90).

Room occupancy = positioning + in-room setup (+ in-room IV only when it was not
placed in the prep bay) + scan + turnover. External preparation (check-in, lab,
gowning, prep-bay cannulation) is NOT counted, so it is never double-counted.

Two model families:

* ``BaselineDurationModel`` — transparent. Every component is a log-normal with
  a published median / sigma; the sum is approximated by Fenton–Wilkinson
  moment matching. Optional calibration multipliers learned from completed
  sessions and an optional per-patient historical duration are blended in with
  explicit shrinkage weights.
* ``QuantileGBMDurationModel`` — scikit-learn HistGradientBoosting with quantile
  loss (or CatBoost MultiQuantile when installed), trained via ``train_duration_model``.
  This is the interface for real historical data; in the prototype it is trained
  on synthetic history only.
"""

from __future__ import annotations

import contextlib
import math
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

from app.core import catalog as C

Z = {0.5: 0.0, 0.8: 0.8416212335729143, 0.9: 1.2815515655446004}

PROTOCOL_CODES = list(C.PROTOCOLS)
MOBILITY_CODES = ["ambulatory", "wheelchair", "stretcher", "icu"]
CATEGORY_CODES = ["OPD", "IPD", "ICU", "ER", "TRANSFER"]
MACHINE_CODES = ["CT-1", "CT-2"]  # the rooms a trained model knows (its training data)
# Rooms a department added (id -> its lane's reference room). The baseline predicts them from their own spec; a
# trained model, which has never seen them, predicts them as their reference room. Filled by DurationRegistry.set_rooms.
ROOM_REFERENCE: dict[str, str] = {}


def reference_room(machine_id: str) -> str | None:
    return machine_id if machine_id in MACHINE_CODES else ROOM_REFERENCE.get(machine_id)
EMERGENCY_CODES = ["none", *C.EMERGENCY_PROFILES]


@dataclass
class DurationInput:
    protocol: str
    contrast: bool
    mobility: str
    category: str
    isolation: bool = False
    machine_id: str | None = None
    iv_in_room: bool = False
    emergency_type: str | None = None
    prior_room_min: float | None = None
    weight_kg: float | None = None

    def validate(self) -> None:
        if self.protocol not in C.PROTOCOLS:
            raise ValueError(f"unknown protocol {self.protocol}")
        if self.mobility not in MOBILITY_CODES:
            raise ValueError(f"unknown mobility {self.mobility}")
        if self.category not in CATEGORY_CODES:
            raise ValueError(f"unknown category {self.category}")
        if self.machine_id is not None and reference_room(self.machine_id) is None:
            raise ValueError(f"unknown machine {self.machine_id}")
        if self.emergency_type is not None and self.emergency_type not in C.EMERGENCY_PROFILES:
            raise ValueError(f"unknown emergency type {self.emergency_type}")
        if C.PROTOCOLS[self.protocol]["contrast_policy"] == "always" and not self.contrast:
            raise ValueError(f"protocol {self.protocol} always requires contrast")


@dataclass
class Component:
    name: str
    phase: str  # pre_scan | scan | turnover
    median: float
    sigma: float

    @property
    def mean(self) -> float:
        return self.median * math.exp(self.sigma ** 2 / 2)

    @property
    def var(self) -> float:
        return (math.exp(self.sigma ** 2) - 1) * self.median ** 2 * math.exp(self.sigma ** 2)

    def quantile(self, q: float) -> float:
        return self.median * math.exp(self.sigma * Z[q])


@dataclass
class DurationPrediction:
    p50: float
    p80: float
    p90: float
    mean: float
    std: float
    uncertainty: float  # (P90 - P50) / P50
    model: str
    components: list[dict] = field(default_factory=list)
    adjustments: dict = field(default_factory=dict)
    phases: dict = field(default_factory=dict)  # phase -> {p50, p90}

    def q(self, name: str) -> float:
        return {"p50": self.p50, "p80": self.p80, "p90": self.p90}[name]

    def as_dict(self) -> dict:
        d = asdict(self)
        for k in ("p50", "p80", "p90", "mean", "std", "uncertainty"):
            d[k] = round(d[k], 3)
        return d


def _components(x: DurationInput, speed_factor: float, setup_extra: float) -> list[Component]:
    proto = C.PROTOCOLS[x.protocol]
    comps: list[Component] = []
    if x.emergency_type:
        m, s = C.EMERGENCY_POSITIONING
        comps.append(Component("positioning (pre-alerted emergency)", "pre_scan", m, s))
    else:
        m, s = C.POSITIONING[x.mobility]
        comps.append(Component(f"positioning ({x.mobility})", "pre_scan", m, s))
    if x.isolation:
        comps.append(Component("isolation precautions", "pre_scan", *C.ISOLATION_POSITIONING))
    if x.contrast:
        comps.append(Component("contrast injector setup", "pre_scan", *C.CONTRAST_SETUP))
    if x.iv_in_room:
        comps.append(Component("IV cannulation in room", "pre_scan", *C.IV_IN_ROOM))
    if setup_extra > 0:
        comps.append(Component("machine-specific setup", "pre_scan", setup_extra, 0.25))
    scan = proto["base_scan_min"]
    if x.emergency_type:
        prof = C.EMERGENCY_PROFILES[x.emergency_type]
        scan = scan * prof["scan_mult"] + prof["scan_extra"]
    comps.append(Component(f"scan ({x.protocol}{' +C' if x.contrast else ''})", "scan", scan * speed_factor,
                           proto["scan_sigma"]))
    comps.append(Component("turnover", "turnover", *C.TURNOVER))
    if x.isolation:
        comps.append(Component("isolation deep clean", "turnover", *C.ISOLATION_TURNOVER))
    if x.category == "ICU" or x.mobility == "icu":
        comps.append(Component("ICU equipment transfer", "turnover", *C.ICU_TURNOVER))
    return comps


def _fenton_wilkinson(comps: list[Component]) -> tuple[float, float, float, float]:
    mean = sum(c.mean for c in comps)
    var = sum(c.var for c in comps)
    sigma2 = math.log(1 + var / mean ** 2)
    mu = math.log(mean) - sigma2 / 2
    return mean, var, mu, math.sqrt(sigma2)


class DurationModel(Protocol):
    label: str

    def predict(self, x: DurationInput) -> DurationPrediction: ...


MODEL_SIGMA = 0.12  # log-scale epistemic uncertainty of the catalogue prior


class BaselineDurationModel:
    """Transparent component model with optional calibration and historical blending."""

    label = "baseline-components-fw-1.0"

    def __init__(self, specs: dict[str, C.MachineSpec] | None = None, calibration: dict[str, float] | None = None,
                 history_weight: float = 0.25, model_sigma: float = MODEL_SIGMA,
                 spread: dict[float, float] | None = None):
        self.model_sigma = model_sigma
        self.specs = specs or C.default_machine_specs()
        self.calibration = calibration or {}  # per-protocol median factors
        self.spread = spread or {}  # conformal P80/P90 factors (see baseline_spread)
        self.history_weight = history_weight

    def predict(self, x: DurationInput) -> DurationPrediction:
        x.validate()
        speed, setup_extra = 1.0, 0.0
        if x.machine_id:
            spec = self.specs[x.machine_id]
            speed = spec.speed_factor
            cap = spec.capabilities.get(x.protocol)
            setup_extra = cap.setup_extra_min if cap else 0.0
        comps = _components(x, speed, setup_extra)
        mean, var, mu, sigma = _fenton_wilkinson(comps)
        # Component variance is aleatoric; add epistemic (model-misspecification) spread so quantiles stay honest.
        sigma = math.sqrt(sigma ** 2 + self.model_sigma ** 2)
        qs = {q: math.exp(mu + sigma * Z[q]) for q in Z}
        adjustments: dict = {}
        factor = 1.0
        cal = self.calibration.get(x.protocol)
        if cal is not None:
            factor *= cal
            adjustments["calibration_factor"] = round(cal, 3)
        if x.prior_room_min and x.prior_room_min > 0:
            blended = (1 - self.history_weight) * qs[0.5] * factor + self.history_weight * x.prior_room_min
            hist_factor = blended / (qs[0.5] * factor)
            factor *= hist_factor
            adjustments["historical_blend"] = {"prior_room_min": x.prior_room_min, "weight": self.history_weight,
                                               "factor": round(hist_factor, 3)}
        qs = {q: v * factor for q, v in qs.items()}
        if self.spread:
            qs[0.8] = max(qs[0.5], qs[0.8] * self.spread.get(0.8, 1.0))
            qs[0.9] = max(qs[0.8], qs[0.9] * self.spread.get(0.9, 1.0))
            adjustments["spread_factors"] = {f"p{int(q * 100)}": f for q, f in sorted(self.spread.items())}
        mean *= factor
        std = math.sqrt(var) * factor
        phases: dict = {}
        for ph in ("pre_scan", "scan", "turnover"):
            pc = [c for c in comps if c.phase == ph]
            if pc:
                pm, pv, pmu, ps = _fenton_wilkinson(pc)
                phases[ph] = {"p50": round(math.exp(pmu) * factor, 3), "p90": round(math.exp(pmu + ps * Z[0.9]) * factor, 3)}
        return DurationPrediction(
            p50=qs[0.5], p80=qs[0.8], p90=qs[0.9], mean=mean, std=std, uncertainty=(qs[0.9] - qs[0.5]) / qs[0.5],
            model=self.label,
            components=[{"name": c.name, "phase": c.phase, "median": round(c.median, 2), "sigma": c.sigma,
                         "p90": round(c.quantile(0.9), 2)} for c in comps],
            adjustments=adjustments, phases=phases)


# --------------------------------------------------------------------------------------------
# Trainable quantile model (interface for future real-world data)
# --------------------------------------------------------------------------------------------

FEATURES = ["protocol", "contrast", "mobility", "category", "isolation", "machine", "iv_in_room", "emergency",
            "weight_kg", "prior_room_min"]
CATEGORICAL = [True, False, True, True, False, True, False, True, False, False]


def encode(x: DurationInput) -> list[float]:
    return [
        PROTOCOL_CODES.index(x.protocol), float(x.contrast), MOBILITY_CODES.index(x.mobility),
        CATEGORY_CODES.index(x.category), float(x.isolation),
        MACHINE_CODES.index(reference_room(x.machine_id)) if x.machine_id else 0, float(x.iv_in_room),
        EMERGENCY_CODES.index(x.emergency_type or "none"),
        float(x.weight_kg) if x.weight_kg is not None else np.nan,
        float(x.prior_room_min) if x.prior_room_min is not None else np.nan,
    ]


QUANTILES = (0.5, 0.8, 0.9)


class QuantileGBMDurationModel:
    """P50/P80/P90 quantile regressors plus split-conformal calibration factors (multiplicative, per quantile)."""

    def __init__(self, models: dict[float, object], label: str, algorithm: str,
                 baseline: BaselineDurationModel | None = None, calibration: dict[float, float] | None = None):
        self.models = models
        self.label = label
        self.algorithm = algorithm
        self.baseline = baseline or BaselineDurationModel()
        self.calibration = calibration or {}
        self.local_factors: dict[str, float] = {}
        self.local_spread: dict[float, float] = {}

    def set_local(self, factors: dict[str, float], spread: dict[float, float]) -> None:
        """A department's adjustment from its own imported room times (services.local_calibration): a per-protocol
        factor and P80/P90 spread on top of the model's own calibration. Not saved with the model artifact."""
        self.local_factors, self.local_spread = dict(factors), dict(spread)

    def _uncalibrated(self, X: np.ndarray) -> np.ndarray:
        # Small batches: a single thread avoids ~70 ms of OpenMP start-up per call (≈2–3 ms instead).
        from threadpoolctl import threadpool_limits

        with threadpool_limits(1) if len(X) <= 256 else contextlib.nullcontext():
            return np.column_stack([np.asarray(self.models[q].predict(X), dtype=float).reshape(-1) for q in QUANTILES])

    def _calibrated(self, X: np.ndarray) -> np.ndarray:
        """With the model's own conformal calibration, without any local adjustment (P50, P80, P90 columns)."""
        return self._uncalibrated(X) * np.array([self.calibration.get(q, 1.0) for q in QUANTILES])

    def local_scale(self, X: np.ndarray, factors: dict[str, float] | None = None,
                    spread: dict[float, float] | None = None) -> np.ndarray:
        """Per-row multipliers for P50/P80/P90 from a local adjustment (1 where there is none)."""
        factors = getattr(self, "local_factors", {}) if factors is None else factors  # older pickles lack it
        spread = getattr(self, "local_spread", {}) if spread is None else spread
        f = np.array([factors.get(PROTOCOL_CODES[int(i)], 1.0) for i in X[:, 0]], dtype=float)
        return np.column_stack([f, f * spread.get(0.8, 1.0), f * spread.get(0.9, 1.0)])

    def _raw(self, X: np.ndarray) -> np.ndarray:
        preds = self._calibrated(X) * self.local_scale(X)
        return np.sort(np.maximum(preds, 0.5), axis=1)  # enforce P50 <= P80 <= P90

    def predict(self, x: DurationInput) -> DurationPrediction:
        x.validate()
        p50, p80, p90 = self._raw(np.array([encode(x)], dtype=float))[0]
        ref = self.baseline.predict(x)
        sigma = math.log(p90 / p50) / Z[0.9] if p90 > p50 else 0.05
        mean = p50 * math.exp(sigma ** 2 / 2)
        std = mean * math.sqrt(math.exp(sigma ** 2) - 1)
        scale = p50 / ref.p50
        phases = {k: {"p50": round(v["p50"] * scale, 3), "p90": round(v["p90"] * scale, 3)} for k, v in ref.phases.items()}
        adjustments = {"reference_baseline_p50": round(ref.p50, 3)}
        local = getattr(self, "local_factors", {})
        if x.protocol in local:
            adjustments["local_import_factor"] = round(local[x.protocol], 4)
        return DurationPrediction(p50=float(p50), p80=float(p80), p90=float(p90), mean=mean, std=std,
                                  uncertainty=float((p90 - p50) / p50), model=self.label,
                                  components=ref.components, adjustments=adjustments, phases=phases)

    def predict_batch(self, xs: list[DurationInput]) -> np.ndarray:
        return self._raw(np.array([encode(x) for x in xs], dtype=float))


def pinball(y: np.ndarray, q_pred: np.ndarray, q: float) -> float:
    d = y - q_pred
    return float(np.mean(np.maximum(q * d, (q - 1) * d)))


def evaluate(model_predict, xs: list[DurationInput], y: np.ndarray) -> dict:
    owner = getattr(model_predict, "__self__", None)
    if owner is not None and hasattr(owner, "predict_batch"):
        preds = owner.predict_batch(xs)  # vectorised path for trained models
    else:
        preds = np.array([[p.p50, p.p80, p.p90] for p in (model_predict(x) for x in xs)])
    return {
        "mae_p50": round(float(np.mean(np.abs(y - preds[:, 0]))), 3),
        "pinball_p50": round(pinball(y, preds[:, 0], 0.5), 4),
        "pinball_p80": round(pinball(y, preds[:, 1], 0.8), 4),
        "pinball_p90": round(pinball(y, preds[:, 2], 0.9), 4),
        "coverage_p80": round(float(np.mean(y <= preds[:, 1])), 3),
        "coverage_p90": round(float(np.mean(y <= preds[:, 2])), 3),
        "n": int(len(y)),
    }


def _fit_quantile_models(algorithm: str, X: np.ndarray, y: np.ndarray, seed: int) -> dict[float, object]:
    models: dict[float, object] = {}
    if algorithm == "sklearn_hgb":
        from sklearn.ensemble import HistGradientBoostingRegressor

        for q in QUANTILES:
            m = HistGradientBoostingRegressor(loss="quantile", quantile=q, max_iter=300, learning_rate=0.06,
                                              max_leaf_nodes=31, min_samples_leaf=20,
                                              categorical_features=np.array(CATEGORICAL), random_state=seed)
            m.fit(X, y)
            models[q] = m
    elif algorithm == "lightgbm":
        try:
            from lightgbm import LGBMRegressor  # type: ignore
        except ImportError as exc:
            raise ValueError("lightgbm is not installed; pip install -r requirements-ml.txt or use sklearn_hgb") from exc
        cat_idx = [i for i, c in enumerate(CATEGORICAL) if c]
        for q in QUANTILES:
            m = LGBMRegressor(objective="quantile", alpha=q, n_estimators=400, learning_rate=0.05, num_leaves=31,
                              min_child_samples=20, random_state=seed, verbose=-1)
            m.fit(X, y, categorical_feature=cat_idx)
            models[q] = m
    elif algorithm == "catboost":
        try:
            from catboost import CatBoostRegressor  # type: ignore
        except ImportError as exc:
            raise ValueError("catboost is not installed; pip install -r requirements-ml.txt or use sklearn_hgb") from exc
        for q in QUANTILES:
            m = CatBoostRegressor(loss_function=f"Quantile:alpha={q}", iterations=500, depth=6, verbose=False,
                                  random_seed=seed, thread_count=-1, allow_writing_files=False)
            m.fit(X, y)
            models[q] = m
    else:
        raise ValueError(f"unknown algorithm {algorithm}")
    return models


def protocol_factors(ratios: dict[str, list[float]], prior: dict[str, float] | None = None, *, min_samples: int = 5,
                     shrink: float = 10.0) -> dict[str, float]:
    """Per-protocol multiplicative P50 factors from observed / predicted-P50 ratios: the median, shrunk towards the
    prior factor (1 when there is none) by n / (n + shrink), clamped to [0.8, 1.25]. A protocol with fewer than
    `min_samples` ratios gets no factor. Used by the live recalibration and the simulation's calibration."""
    prior = prior or {}
    out = {}
    for proto, r in ratios.items():
        if len(r) < min_samples:
            continue
        f0 = prior.get(proto, 1.0)
        out[proto] = max(0.8, min(1.25, f0 + (statistics.median(r) - f0) * len(r) / (len(r) + shrink)))
    return out


def conformal_factors(raw: np.ndarray, y: np.ndarray) -> dict[float, float]:
    """Split-conformal calibration on log-ratio scores: for each quantile q the factor c_q is the
    ceil((n+1)q)/n empirical quantile of y / q_hat, so that y <= c_q * q_hat holds with probability >= q on
    exchangeable new data (P50 uses the plain median ratio). Multiplicative, because durations are
    heteroscedastic (longer exams vary more)."""
    n = len(y)
    out: dict[float, float] = {}
    for j, q in enumerate(QUANTILES):
        ratios = np.sort(y / np.maximum(raw[:, j], 0.5))
        level = 0.5 if q == 0.5 else min(1.0, math.ceil((n + 1) * q) / n)
        out[q] = round(float(np.quantile(ratios, level, method="higher")), 4)
    return out


def baseline_spread(model: BaselineDurationModel, xs: list[DurationInput], y: np.ndarray | list[float]) -> dict[float, float]:
    """Conformal P80/P90 factors for the baseline, fitted on labelled history (the median is left to the
    per-protocol calibration). Computed against the model *without* spread, so refitting on the same history is
    idempotent. Clamped to [0.8, 1.6] so a short or odd history cannot collapse or explode the band."""
    unspread = BaselineDurationModel(model.specs, calibration=model.calibration, history_weight=model.history_weight,
                                     model_sigma=model.model_sigma)
    raw = np.array([[p.p50, p.p80, p.p90] for p in (unspread.predict(x) for x in xs)])
    f = conformal_factors(raw, np.asarray(y, dtype=float))
    return {q: min(1.6, max(0.8, f[q])) for q in (0.8, 0.9)}


def train_duration_model(xs: list[DurationInput], y: np.ndarray, *, algorithm: str = "sklearn_hgb",
                         test_fraction: float = 0.2, calibration_fraction: float = 0.2, seed: int = 7,
                         label: str | None = None) -> tuple[QuantileGBMDurationModel, dict]:
    """Train P50/P80/P90 quantile models, calibrate them on a held-out calibration split, and report holdout
    metrics (calibrated, uncalibrated and the transparent baseline) on a separate test split."""
    if len(xs) != len(y) or len(xs) < 200:
        raise ValueError("need at least 200 labelled samples")
    rng = np.random.default_rng(seed)
    idx = rng.permutation(len(xs))
    n_test = max(50, int(len(xs) * test_fraction))
    n_cal = max(50, int(len(xs) * calibration_fraction))
    test_idx, cal_idx, train_idx = idx[:n_test], idx[n_test:n_test + n_cal], idx[n_test + n_cal:]
    X = np.array([encode(x) for x in xs], dtype=float)
    models = _fit_quantile_models(algorithm, X[train_idx], y[train_idx], seed)
    model = QuantileGBMDurationModel(models, label or f"duration-{algorithm}", algorithm)
    raw_cal = model._uncalibrated(X[cal_idx])
    uncalibrated_test = evaluate(model.predict, [xs[i] for i in test_idx], y[test_idx])
    model.calibration = conformal_factors(raw_cal, y[cal_idx])
    test_x = [xs[i] for i in test_idx]
    metrics = {
        "model": evaluate(model.predict, test_x, y[test_idx]),
        "model_uncalibrated": uncalibrated_test,
        "baseline": evaluate(BaselineDurationModel().predict, test_x, y[test_idx]),
        "calibration": {"method": "split-conformal, multiplicative (log-ratio scores)",
                        "factors": {f"p{int(q * 100)}": f for q, f in model.calibration.items()}},
        "n_train": int(len(train_idx)),
        "n_calibration": int(len(cal_idx)),
        "n_test": int(len(test_idx)),
    }
    metrics["mae_improvement_pct"] = round(
        100 * (1 - metrics["model"]["mae_p50"] / metrics["baseline"]["mae_p50"]), 1) if metrics["baseline"]["mae_p50"] else 0.0
    return model, metrics


def save_model(model: QuantileGBMDurationModel, path: Path) -> None:
    import joblib

    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"models": model.models, "label": model.label, "algorithm": model.algorithm,
                 "calibration": model.calibration}, path)


def load_model(path: Path) -> QuantileGBMDurationModel:
    import joblib

    d = joblib.load(path)
    return QuantileGBMDurationModel(d["models"], d["label"], d["algorithm"], calibration=d.get("calibration"))


class DurationRegistry:
    """Process-wide active duration model (baseline unless a trained model is activated)."""

    def __init__(self) -> None:
        self.baseline = BaselineDurationModel()
        self.active: DurationModel = self.baseline
        self.active_version_id: int | None = None

    def set_calibration(self, calibration: dict[str, float], spread: dict[float, float] | None = None) -> None:
        self.baseline.calibration = calibration
        self.baseline.spread = spread or {}

    def activate(self, model: DurationModel, version_id: int | None) -> None:
        self.active = model
        self.active_version_id = version_id
        ref = getattr(model, "baseline", None)  # a trained model's phase reference must know the added rooms too
        if isinstance(ref, BaselineDurationModel) and ref is not self.baseline:
            ref.specs = dict(self.baseline.specs)

    def set_rooms(self, specs: dict[str, C.MachineSpec]) -> None:
        """Bring the models' room table in line with the department's rooms (the database). Called whenever the
        rooms are read for planning, so a room added in another API process is picked up on its next plan."""
        extra = {mid: C.lane_machine(s.lane) for mid, s in specs.items() if mid not in MACHINE_CODES}
        if extra != ROOM_REFERENCE:
            ROOM_REFERENCE.clear()
            ROOM_REFERENCE.update(extra)
        for model in (self.baseline, getattr(self.active, "baseline", None)):
            if isinstance(model, BaselineDurationModel):
                model.specs = {**{k: v for k, v in model.specs.items() if k in MACHINE_CODES}, **specs}

    def reset(self) -> None:
        self.baseline = BaselineDurationModel()
        self.active = self.baseline
        self.active_version_id = None

    def predict(self, x: DurationInput) -> DurationPrediction:
        return self.active.predict(x)


registry = DurationRegistry()
