"""Deterministic synthetic cohort generator (seeded) and simulation ground truth.

Everything here is synthetic. "Truth" values are what the simulator plays out as
reality; they deliberately differ from the baseline predictor's assumptions so
that prediction error is measurable and learnable.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from app.core import catalog as C

TRUE_SCAN_FACTOR = {"brain": 1.08, "chest": 0.97, "abdomen": 1.12, "cta": 1.05}
TRUE_POSITIONING = {"ambulatory": 1.6, "wheelchair": 2.8, "stretcher": 4.4, "icu": 10.5}
AGE_BANDS = ["18-29", "30-39", "40-49", "50-59", "60-69", "70-79", "80+"]
NOTES = {
    "brain": ["Headache, rule out intracranial lesion", "Follow-up of known small meningioma", "Dizziness work-up"],
    "chest": ["Lung nodule surveillance", "Persistent cough work-up", "Staging follow-up"],
    "abdomen": ["Abdominal pain work-up", "Post-operative follow-up", "Liver lesion characterisation"],
    "cta": ["Aortic aneurysm surveillance", "Peripheral arterial disease", "Carotid stenosis assessment"],
}

REFERRING = [
    dict(code="HOSP-A", name="Hospital A — Community Hospital (referring)", x=12.0, y=22.0),
    dict(code="HOSP-C", name="District Hospital C (referring)", x=86.0, y=18.0),
    dict(code="HOSP-D", name="District Hospital D (referring)", x=20.0, y=84.0),
    dict(code="HOSP-E", name="Community Hospital E (referring)", x=88.0, y=80.0),
]
RECEIVING = dict(code="HOSP-B", name="Hospital B — Smart CT Flow Medical Center (receiving)", x=52.0, y=50.0)


def ln(rng: np.random.Generator, median: float, sigma: float) -> float:
    return float(median * math.exp(rng.normal(0.0, sigma)))


@dataclass
class Truth:
    positioning: float
    setup: float
    scan_base: float  # before machine speed factor
    turnover: float
    iv_in_room: float
    prep: dict[str, float]
    lateness: float

    def occupancy(self, spec: C.MachineSpec, protocol: str, *, iv_in_room: bool) -> dict[str, float]:
        cap = spec.capabilities.get(protocol)
        extra = cap.setup_extra_min if cap else 0.0
        setup = self.setup + (extra * 1.1 if extra else 0.0) + (self.iv_in_room if iv_in_room else 0.0)
        scan = self.scan_base * spec.speed_factor
        return {"positioning": self.positioning, "setup": setup, "scan": scan, "turnover": self.turnover,
                "total": self.positioning + setup + scan + self.turnover}


@dataclass
class SynthPatient:
    pseudo_id: str
    category: str
    mobility: str
    isolation: bool
    age_band: str
    sex: str
    weight_kg: float
    egfr: float | None
    egfr_recent: bool
    contrast_allergy: bool
    iv_in_situ: bool
    prior_room_min: float | None
    clinical_note: str


@dataclass
class SynthExam:
    index: int
    patient: SynthPatient
    protocol: str
    contrast: bool
    priority: int
    truth: Truth
    emergency_type: str | None = None
    door_at: float | None = None
    transfer: SynthTransfer | None = None

    @property
    def preferred_lane(self) -> str:
        return C.preferred_lane(contrast=self.contrast, category=self.patient.category,
                                mobility=self.patient.mobility, isolation=self.patient.isolation)

    @property
    def is_emergency(self) -> bool:
        return self.emergency_type is not None

    def prep_plan(self, *, prep_bay: bool) -> list[tuple[str, bool]]:
        """External preparation steps as (kind, uses_bay)."""
        p = self.patient
        return C.prep_steps(category=p.category, mobility=p.mobility, contrast=self.contrast,
                            egfr_recent=p.egfr_recent, iv_in_situ=p.iv_in_situ, emergency=self.is_emergency,
                            prep_bay=prep_bay)

    def iv_in_room(self, *, prep_bay: bool) -> bool:
        return self.contrast and not self.patient.iv_in_situ and not prep_bay and not self.is_emergency


@dataclass
class SynthTransfer:
    code: str
    referring_code: str
    request_at: float
    planned_departure: float
    route: list[list[float]]
    distance_km: float
    profile: dict = field(default_factory=dict)

    def travel_minutes(self) -> float:
        return truth_elapsed_to_km(self.profile, self.distance_km, self.distance_km)


def pseudo_id(rng: np.random.Generator, used: set[str]) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    while True:
        pid = "PX-" + "".join(alphabet[i] for i in rng.integers(0, len(alphabet), 4))
        if pid not in used:
            used.add(pid)
            return pid


def sample_truth(rng: np.random.Generator, *, protocol: str, contrast: bool, mobility: str, category: str,
                 isolation: bool, emergency_type: str | None = None) -> Truth:
    if emergency_type:
        positioning = ln(rng, 2.2, 0.38)
    else:
        positioning = ln(rng, TRUE_POSITIONING[mobility], C.POSITIONING[mobility][1] + 0.05)
    if isolation:
        positioning += ln(rng, 3.4, 0.3)
    if rng.random() < 0.04:  # claustrophobia, difficult positioning, re-scan preparation…
        positioning += float(rng.exponential(4.0))
    setup = ln(rng, 1.7, 0.35) if contrast else 0.0
    scan = C.PROTOCOLS[protocol]["base_scan_min"] * TRUE_SCAN_FACTOR[protocol]
    if emergency_type:
        prof = C.EMERGENCY_PROFILES[emergency_type]
        scan = scan * prof["scan_mult"] + prof["scan_extra"]
    scan = ln(rng, scan, C.PROTOCOLS[protocol]["scan_sigma"] + 0.03)
    turnover = ln(rng, 2.7, 0.28)
    if isolation:
        turnover += ln(rng, 8.5, 0.25)
    if category == "ICU" or mobility == "icu":
        turnover += ln(rng, 1.8, 0.3)
    prep = {k: ln(rng, m, s + 0.03) for k, (m, s) in C.PREP.items()}
    prep["gown"] = prep["gown_head"] if protocol == "brain" else prep["gown_body"]
    if category == "OPD":
        lateness = float(rng.normal(0, 4)) + (float(rng.uniform(8, 25)) if rng.random() < 0.08 else 0.0)
    elif category in ("IPD", "ICU"):
        lateness = float(rng.normal(2.0, 3.0))
    else:
        lateness = 0.0
    return Truth(positioning, setup, scan, turnover, ln(rng, 6.3, 0.35), prep, lateness)


def _patient(rng: np.random.Generator, used: set[str], category: str, *, protocol: str, contrast: bool) -> SynthPatient:
    if category == "OPD":
        mobility = "ambulatory" if rng.random() < 0.85 else "wheelchair"
    elif category == "IPD":
        mobility = str(rng.choice(["ambulatory", "wheelchair", "stretcher"], p=[0.25, 0.35, 0.40]))
    elif category == "ICU":
        mobility = "icu"
    elif category == "TRANSFER":
        mobility = "stretcher" if rng.random() < 0.7 else "wheelchair"
    else:
        mobility = "stretcher"
    isolation = bool(rng.random() < {"IPD": 0.06, "ICU": 0.15}.get(category, 0.01))
    weight = float(np.clip(rng.normal(68, 14), 38, 190))
    if rng.random() < 0.01:
        weight = float(rng.uniform(205, 235))
    egfr = float(np.clip(rng.normal(78, 20), 20, 120)) if contrast else None
    return SynthPatient(
        pseudo_id=pseudo_id(rng, used), category=category, mobility=mobility, isolation=isolation,
        age_band=str(rng.choice(AGE_BANDS)), sex="F" if rng.random() < 0.5 else "M", weight_kg=round(weight, 1),
        egfr=round(egfr, 0) if egfr else None,
        egfr_recent=bool(rng.random() < {"IPD": 0.85, "ICU": 0.95, "TRANSFER": 0.9}.get(category, 0.6)),
        contrast_allergy=bool(rng.random() < 0.03),
        iv_in_situ=bool(rng.random() < {"ICU": 0.95, "IPD": 0.5, "TRANSFER": 0.6}.get(category, 0.0)),
        prior_room_min=None, clinical_note=str(rng.choice(NOTES[protocol])) + " (synthetic)")


def generate_cohort(n: int, seed: int, *, contrast_bias: float = 0.0, transfer_share: float = 0.05,
                    used_ids: set[str] | None = None) -> list[SynthExam]:
    """Scheduled (non-emergency) exams for one day, in booking order."""
    if n < 1 or n > 1000:
        raise ValueError("cohort size must be between 1 and 1000")
    rng = np.random.default_rng(seed)
    used = used_ids if used_ids is not None else set()
    n_tr = int(round(n * transfer_share))
    cats = list(rng.choice(["OPD", "IPD", "ICU"], size=n - n_tr, p=[0.64, 0.29, 0.07])) + ["TRANSFER"] * n_tr
    rng.shuffle(cats)
    protos = list(C.PROTOCOLS)
    weights = np.array([C.PROTOCOLS[p]["mix_weight"] for p in protos])
    weights = weights / weights.sum()
    exams: list[SynthExam] = []
    tr_count = 0
    for i, cat in enumerate(cats):
        protocol = str(rng.choice(protos, p=weights))
        rate = C.PROTOCOLS[protocol]["default_contrast_rate"]
        contrast = True if rate >= 1.0 else bool(rng.random() < min(1.0, rate + contrast_bias))
        p = _patient(rng, used, str(cat), protocol=protocol, contrast=contrast)
        priority = 3
        if cat == "ICU" or cat == "TRANSFER" or (cat == "IPD" and rng.random() < 0.2):
            priority = 2
        truth = sample_truth(rng, protocol=protocol, contrast=contrast, mobility=p.mobility, category=p.category,
                             isolation=p.isolation)
        if rng.random() < 0.3:
            base_total = truth.positioning + truth.setup + truth.scan_base + truth.turnover
            p.prior_room_min = round(base_total * float(math.exp(rng.normal(0, 0.15))), 1)
        ex = SynthExam(i, p, protocol, contrast, priority, truth)
        if cat == "TRANSFER":
            tr_count += 1
            ex.transfer = generate_transfer(rng, tr_count, request_at=float(rng.uniform(8 * 60 + 30, 17 * 60)))
        exams.append(ex)
    return exams


BUILTIN_EMERGENCY_MIX = {"stroke": 0.35, "trauma": 0.25, "pulmonary_embolism": 0.2, "acute_abdomen": 0.2}
_ACTIVE = object()


def generate_emergencies(k: int, seed: int, *, window: tuple[float, float] = (8 * 60 + 40, 19 * 60),
                         used_ids: set[str] | None = None, profile: object = _ACTIVE) -> list[SynthExam]:
    """Emergency arrivals in ``window``. With an empirical profile (default, see app.simulation.empirical) the
    arrival time of day, the type mix and the age bands follow public ED data; ``profile=None`` (or
    SMARTCT_SYNTHETIC_PROFILE=builtin) keeps the original uniform arrivals and hand-set mix."""
    from app.simulation.empirical import emergency_profile, sample_minutes

    prof = emergency_profile() if profile is _ACTIVE else profile
    rng = np.random.default_rng(seed + 7_777)
    used = used_ids if used_ids is not None else set()
    if prof is None:
        doors = np.sort(rng.uniform(window[0], window[1], size=k))
        mix = BUILTIN_EMERGENCY_MIX
    else:
        doors = np.sort(sample_minutes(rng, prof.hourly, window, k))
        mix = prof.type_mix
    types = list(C.EMERGENCY_PROFILES)
    weights = np.array([mix[t] for t in types], dtype=float)
    out = []
    for i, door in enumerate(doors):
        et = str(rng.choice(types, p=weights / weights.sum()))
        prof_et = C.EMERGENCY_PROFILES[et]
        p = _patient(rng, used, "ER", protocol=prof_et["protocol"], contrast=prof_et["contrast"])
        if prof is not None:
            p.age_band = str(rng.choice(AGE_BANDS, p=[prof.age_bands[a] for a in AGE_BANDS]))
        p.iv_in_situ = True  # cannula placed in the ED
        p.egfr_recent = True  # eGFR waived / point-of-care for emergencies
        truth = sample_truth(rng, protocol=prof_et["protocol"], contrast=prof_et["contrast"], mobility="stretcher",
                             category="ER", isolation=False, emergency_type=et)
        out.append(SynthExam(10_000 + i, p, prof_et["protocol"], prof_et["contrast"], 1, truth, emergency_type=et,
                             door_at=float(door)))
    return out


# --------------------------------------------------------------------------------------------
# Transfers: synthetic route + ground-truth traffic profile
# --------------------------------------------------------------------------------------------

def make_route(rng: np.random.Generator, a: tuple[float, float], b: tuple[float, float], *,
               profile: object = _ACTIVE) -> list[list[float]]:
    """Schematic route on the synthetic map. With a road profile (default) its length is the straight distance
    times a road detour factor sampled from OpenStreetMap routing between hospitals; ``profile=None`` keeps the
    original nearly straight route."""
    from app.simulation.empirical import road_profile

    prof = road_profile() if profile is _ACTIVE else profile
    if prof is not None:
        return _road_route(rng, a, b, prof)
    pts = [list(a)]
    n = int(rng.integers(3, 6))
    dx, dy = b[0] - a[0], b[1] - a[1]
    for i in range(1, n):
        f = i / n
        jitter = float(rng.normal(0, 3.0))
        pts.append([round(a[0] + dx * f - dy * 0.08 * jitter / 3, 2), round(a[1] + dy * f + dx * 0.08 * jitter / 3, 2)])
    pts.append(list(b))
    return pts


def _road_route(rng: np.random.Generator, a: tuple[float, float], b: tuple[float, float], prof) -> list[list[float]]:  # noqa: ANN001
    straight = math.dist(a, b)
    median, sigma = prof.detour(straight)
    target = straight * float(np.clip(median * math.exp(rng.normal(0, sigma)), 1.02, 2.2))
    n = int(rng.integers(6, 10))
    dx, dy = b[0] - a[0], b[1] - a[1]
    sign = 1.0 if rng.random() < 0.5 else -1.0
    z = [sign * (-1) ** i * (0.5 + abs(float(rng.normal(0, 0.5)))) for i in range(1, n)]  # alternating bends

    def build(k: float) -> list[list[float]]:
        pts = [list(a)]
        for i in range(1, n):
            f = i / n
            pts.append([round(a[0] + dx * f - dy * k * z[i - 1], 2), round(a[1] + dy * f + dx * k * z[i - 1], 2)])
        return pts + [list(b)]

    lo, hi = 0.0, 1.0
    for _ in range(40):  # length grows with the bend amplitude k: bisect to the target road length
        mid = (lo + hi) / 2
        pts = build(mid)
        if sum(math.dist(p, q) for p, q in zip(pts, pts[1:])) < target:
            lo = mid
        else:
            hi = mid
    return build((lo + hi) / 2)


def make_profile(rng: np.random.Generator, distance: float, *, force_delay: float | None = None,
                 profile: object = _ACTIVE) -> dict:
    """Ground-truth traffic for a route of ``distance`` road km. Base speed: free-flow speed for that distance
    from the road profile (default), else the original 51 km/h assumption. Congestion stretches and incidents
    are synthetic either way (no traffic data)."""
    from app.simulation.empirical import road_profile

    prof = road_profile() if profile is _ACTIVE else profile
    if prof is None:
        speed = 0.85 * float(math.exp(rng.normal(0, 0.08)))
    else:
        median, sigma = prof.speed_kmh(distance)
        speed = float(np.clip(median * math.exp(rng.normal(0, sigma)), 20.0, 110.0)) / 60.0
    segments = []
    for _ in range(int(rng.integers(1, 3))):
        start = float(rng.uniform(0.1, 0.8)) * distance
        length = float(rng.uniform(1.5, 4.5))
        segments.append([round(start, 2), round(min(distance, start + length), 2), round(float(rng.uniform(1.4, 2.2)), 2)])
    events = []
    if force_delay is not None or rng.random() < 0.35:
        events.append({"at_km": round(float(rng.uniform(0.3, 0.75)) * distance, 2),
                       "delay_min": round(force_delay if force_delay is not None else float(rng.uniform(3, 9)), 1),
                       "label": "Traffic incident (simulated)"})
    return {"speed_km_per_min": round(speed, 4), "segments": segments, "events": events}


def truth_elapsed_to_km(profile: dict, distance: float, km: float) -> float:
    """Ground-truth minutes needed to cover the first `km` of the route (including delays)."""
    v = profile["speed_km_per_min"]
    t = km / v
    for a, b, stretch in profile.get("segments", []):
        overlap = max(0.0, min(km, b) - a)
        t += overlap / v * (stretch - 1.0)
    for ev in profile.get("events", []):
        if ev["at_km"] < km:
            t += ev["delay_min"]
    return t


def truth_km_at(profile: dict, distance: float, elapsed: float) -> tuple[float, float, float]:
    """Position after `elapsed` minutes: (km, current speed km/min, remaining delay min at this point)."""
    if elapsed <= 0:
        return 0.0, 0.0, 0.0
    total = truth_elapsed_to_km(profile, distance, distance)
    if elapsed >= total:
        return distance, 0.0, 0.0
    lo, hi = 0.0, distance
    for _ in range(40):
        mid = (lo + hi) / 2
        if truth_elapsed_to_km(profile, distance, mid) <= elapsed:
            lo = mid
        else:
            hi = mid
    km = lo
    # Is the ambulance currently held at an incident?
    for ev in profile.get("events", []):
        t_arrive = truth_elapsed_to_km(profile, distance, ev["at_km"])  # excludes this event's delay
        if t_arrive <= elapsed < t_arrive + ev["delay_min"]:
            return ev["at_km"], 0.0, t_arrive + ev["delay_min"] - elapsed
    v = profile["speed_km_per_min"]
    for a, b, stretch in profile.get("segments", []):
        if a <= km < b:
            v = v / stretch
    return km, v, 0.0


def generate_transfer(rng: np.random.Generator, n: int, *, request_at: float, referring: dict | None = None,
                      force_delay: float | None = None) -> SynthTransfer:
    from app.simulation.empirical import road_profile

    ref = referring or REFERRING[int(rng.integers(0, len(REFERRING)))]
    a, b = (ref["x"], ref["y"]), (RECEIVING["x"], RECEIVING["y"])
    # The caller's stream always draws the built-in route and traffic, so the rest of a generated day (patients
    # drawn after this transfer) does not depend on the road model.
    route = make_route(rng, a, b, profile=None)
    dist = sum(math.dist(p, q) for p, q in zip(route, route[1:]))
    profile = make_profile(rng, dist, force_delay=force_delay, profile=None)
    roads = road_profile()
    if roads is not None:  # road model: redraw from this transfer's own stream (spawn does not advance `rng`)
        own = rng.spawn(1)[0]
        route = make_route(own, a, b, profile=roads)
        dist = sum(math.dist(p, q) for p, q in zip(route, route[1:]))
        profile = make_profile(own, dist, force_delay=force_delay, profile=roads)
    return SynthTransfer(code=f"TR-{n:03d}", referring_code=ref["code"], request_at=request_at,
                         planned_departure=request_at + 25.0, route=route, distance_km=round(dist, 2), profile=profile)
