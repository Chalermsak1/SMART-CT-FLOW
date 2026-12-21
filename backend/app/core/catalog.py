"""Reference data shared by the predictor, scheduler and simulator.

All numbers are synthetic, chosen to be plausible for a 2-scanner department.
They are NOT clinically validated and must be replaced with local data.
"""

from __future__ import annotations

from dataclasses import dataclass, field

OPERATING_START_MIN = 8 * 60  # 08:00
OPERATING_END_MIN = 20 * 60  # 20:00 (12-hour window)
PREP_BAY_COUNT = 3
DEFAULT_PATIENTS = 95

PROTOCOLS: dict[str, dict] = {
    "brain": dict(name="CT Brain", body_region="head", base_scan_min=2.5, scan_sigma=0.15,
                  contrast_policy="optional", default_contrast_rate=0.10, mix_weight=0.42),
    "chest": dict(name="CT Chest", body_region="chest", base_scan_min=3.5, scan_sigma=0.15,
                  contrast_policy="optional", default_contrast_rate=0.40, mix_weight=0.27),
    "abdomen": dict(name="CT Abdomen / Pelvis", body_region="abdomen", base_scan_min=5.0, scan_sigma=0.16,
                    contrast_policy="optional", default_contrast_rate=0.75, mix_weight=0.22),
    "cta": dict(name="CT Angiography", body_region="vascular", base_scan_min=6.0, scan_sigma=0.18,
                contrast_policy="always", default_contrast_rate=1.0, mix_weight=0.09),
}

MACHINES: list[dict] = [
    dict(id="CT-1", name="CT-1 Fast-Track (64-slice)", lane="fast_track", speed_factor=1.0, icu_capable=False,
         max_weight_kg=200, injector="single", injector_prime_min=2.0, transport_from_ed_min=1.0, ae_title="CT1"),
    dict(id="CT-2", name="CT-2 Complex (128-slice)", lane="complex", speed_factor=0.95, icu_capable=True,
         max_weight_kg=250, injector="dual", injector_prime_min=1.0, transport_from_ed_min=2.0, ae_title="CT2"),
]

# machine -> protocol -> (supported, contrast_supported, setup_extra_min, preferred)
CAPABILITIES: dict[str, dict[str, tuple[bool, bool, float, bool]]] = {
    "CT-1": {"brain": (True, True, 0.0, True), "chest": (True, True, 0.0, False),
             "abdomen": (True, True, 0.0, False), "cta": (True, True, 1.0, False)},
    "CT-2": {"brain": (True, True, 0.0, False), "chest": (True, True, 0.0, True),
             "abdomen": (True, True, 0.0, True), "cta": (True, True, 0.0, True)},
}

# Emergency presentations -> (protocol, contrast, scan multiplier, extra scan minutes)
# await_egfr: whether this pathway waits for a kidney-function result before contrast when none is available.
# These are demonstration protocol settings, not clinical guidance: each radiology department sets its own.
EMERGENCY_PROFILES: dict[str, dict] = {
    "stroke": dict(protocol="cta", contrast=True, scan_mult=1.0, scan_extra=2.0, label="Code Stroke (NCCT + CTA)",
                   await_egfr=False),
    "trauma": dict(protocol="abdomen", contrast=True, scan_mult=1.8, scan_extra=0.0, label="Major trauma (whole body)",
                   await_egfr=False),
    "pulmonary_embolism": dict(protocol="cta", contrast=True, scan_mult=0.9, scan_extra=0.0, label="CTPA (suspected PE)",
                               await_egfr=True),
    "acute_abdomen": dict(protocol="abdomen", contrast=True, scan_mult=1.0, scan_extra=0.0, label="Acute abdomen",
                          await_egfr=True),
}

# Transparent baseline duration components: (median minutes, lognormal sigma) ------------------
POSITIONING = {"ambulatory": (1.5, 0.30), "wheelchair": (2.5, 0.30), "stretcher": (4.0, 0.35), "icu": (9.0, 0.40)}
EMERGENCY_POSITIONING = (2.0, 0.35)  # pre-alerted team, patient on ED trolley
ISOLATION_POSITIONING = (3.0, 0.30)
CONTRAST_SETUP = (1.5, 0.30)  # connect injector, test bolus (in-room)
IV_IN_ROOM = (6.0, 0.35)  # only when the cannula was not placed in the prep bay
TURNOVER = (2.5, 0.25)
# Room time assumed for a scan the scanner reports without a matching order (e.g. an unregistered trauma patient):
# (P50, P90) minutes, until the scanner reports it ended.
UNSCHEDULED_PROCEDURE = (15.0, 25.0)
ISOLATION_TURNOVER = (8.0, 0.25)
ICU_TURNOVER = (1.5, 0.30)
REGION_CHANGEOVER_MIN = 0.5

# External preparation (NOT room occupancy): (median, sigma)
PREP = {
    "check_in": (4.0, 0.30),
    "screening": (2.0, 0.30),
    "lab_egfr": (16.0, 0.30),
    "gown_head": (1.5, 0.30),
    "gown_body": (3.5, 0.30),
    "iv_cannulation": (6.0, 0.30),
    "handover": (3.0, 0.30),
    "ed_transport": (1.5, 0.30),
}
BAY_OVERHEAD_MIN = 1.0
TRANSFER_REGISTRATION_MANUAL_MIN = 12.0
TRANSFER_REGISTRATION_PREREGISTERED_MIN = 1.0

PRIORITY_WEIGHT = {1: 20, 2: 4, 3: 1}
MAX_WAIT_MIN = {1: 5.0, 2: 45.0, 3: 120.0}
LANE_TOLERANCE_MIN = 6.0
# Day (booking) plan density: planned room time = P50 x slack. The most generous slack whose plan still ends by the
# target is used, so a light day keeps spare minutes between patients. A day that does not fit even at the last
# slack is booked at it and runs past the target. 1.15 is the floor, a safety margin for predictions that run short:
# with the uncalibrated model (as the live system starts, before enough scans complete) P50 x 1.08, the former fixed
# value, still ran late on high-volume days and more than doubled routine waits. Calibrated predictions remove most
# of that; 1.15 then costs about 90 minutes more overtime than 1.08 on a 120-patient day for about 5 minutes less
# wait per patient. A judgment call, chosen on seeds outside the benefit study's range (docs/BENEFIT.md).
DAY_PLAN_SLACKS = (1.25, 1.2, 1.15)
DAY_PLAN_TARGET_END_MIN = OPERATING_END_MIN - 30  # 19:30: room for drift and emergencies before closing


@dataclass(frozen=True)
class Capability:
    supported: bool
    contrast_supported: bool
    setup_extra_min: float
    preferred: bool


@dataclass(frozen=True)
class MachineSpec:
    id: str
    lane: str
    speed_factor: float
    icu_capable: bool
    max_weight_kg: float
    injector_prime_min: float
    transport_from_ed_min: float
    staff_ready: bool = True
    capabilities: dict[str, Capability] = field(default_factory=dict)


def default_machine_specs() -> dict[str, MachineSpec]:
    specs = {}
    for m in MACHINES:
        caps = {p: Capability(*v) for p, v in CAPABILITIES[m["id"]].items()}
        specs[m["id"]] = MachineSpec(
            id=m["id"], lane=m["lane"], speed_factor=m["speed_factor"], icu_capable=m["icu_capable"],
            max_weight_kg=m["max_weight_kg"], injector_prime_min=m["injector_prime_min"],
            transport_from_ed_min=m["transport_from_ed_min"], capabilities=caps)
    return specs


def preferred_lane(*, contrast: bool, category: str, mobility: str, isolation: bool) -> str:
    """CT-1 fast-track: non-contrast, ambulatory OPD. CT-2 complex: contrast, IPD, ICU, complex positioning."""
    if contrast or category in ("IPD", "ICU", "TRANSFER") or mobility in ("stretcher", "icu") or isolation:
        return "complex"
    return "fast_track"


def lane_machine(lane: str) -> str:
    """The lane's reference room. A department may add rooms to a lane; they work like this one."""
    return "CT-1" if lane == "fast_track" else "CT-2"


REFERENCE_ROOMS = frozenset(m["id"] for m in MACHINES)  # never removed; the benefit study models exactly these


def lane_rooms(specs: dict[str, MachineSpec], lane: str) -> frozenset[str]:
    """Every room of a lane: a second complex room is as much "in lane" for a complex patient as CT-2."""
    return frozenset(mid for mid, s in specs.items() if s.lane == lane) | {lane_machine(lane)}


def planning_weight(weight_kg: float | None) -> float:
    """The weight the planner checks against a table limit: the recorded weight, or 0 when not known.

    An unknown weight never blocks a room; the readiness card shows it as not known so staff ask before the scan.
    """
    return float(weight_kg) if weight_kg is not None else 0.0


def compatibility(spec: MachineSpec, *, protocol: str, contrast: bool, category: str, mobility: str,
                  weight_kg: float) -> tuple[bool, str | None]:
    cap = spec.capabilities.get(protocol)
    if cap is None or not cap.supported:
        return False, f"{spec.id} does not support protocol {protocol}"
    if contrast and not cap.contrast_supported:
        return False, f"{spec.id} cannot perform contrast {protocol}"
    if (category == "ICU" or mobility == "icu") and not spec.icu_capable:
        return False, f"{spec.id} is not equipped for ICU patients (monitoring / ventilator)"
    if weight_kg > spec.max_weight_kg:
        return False, f"patient weight exceeds {spec.id} table limit ({spec.max_weight_kg:.0f} kg)"
    return True, None


def changeover_min(spec: MachineSpec, prev_protocol: str | None, prev_contrast: bool | None,
                   protocol: str, contrast: bool) -> float:
    """Sequence-dependent changeover between consecutive exams on one machine."""
    if prev_protocol is None:
        return 0.0
    c = 0.0
    if contrast and not prev_contrast:
        c += spec.injector_prime_min
    if PROTOCOLS[prev_protocol]["body_region"] != PROTOCOLS[protocol]["body_region"]:
        c += REGION_CHANGEOVER_MIN
    return c


def gown_kind(protocol: str) -> str:
    return "gown_head" if protocol == "brain" else "gown_body"


def prep_steps(*, category: str, mobility: str, contrast: bool, egfr_recent: bool | None, iv_in_situ: bool | None,
               emergency: bool, prep_bay: bool = True, contrast_screened: bool = True,
               await_egfr: bool = True) -> list[tuple[str, bool]]:
    """External preparation steps (kind, uses_prep_bay) — never part of room occupancy.

    An emergency is prepared in the ED (no prep bay): whatever the CT-readiness checklist still lacks for a contrast
    scan (safety screen, a kidney-function result where the pathway waits for one, an IV line), then the transport.
    """
    if emergency:
        steps = []
        if contrast and not contrast_screened:
            steps.append(("screening", False))
        if contrast and not egfr_recent and await_egfr:
            steps.append(("lab_egfr", False))
        if contrast and not iv_in_situ:
            steps.append(("iv_cannulation", False))
        return [*steps, ("ed_transport", False)]
    steps: list[tuple[str, bool]] = []
    if category == "OPD":
        steps.append(("check_in", False))
    if category in ("IPD", "ICU", "TRANSFER"):
        steps.append(("handover", False))
    if contrast:
        steps.append(("screening", False))
        if not egfr_recent and await_egfr:
            steps.append(("lab_egfr", False))
    if category in ("OPD", "TRANSFER") or (category == "IPD" and mobility != "stretcher"):
        steps.append(("gown", False))
    if contrast and not iv_in_situ and prep_bay:
        steps.append(("iv_cannulation", True))
    return steps
