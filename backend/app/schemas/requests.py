"""Validated request bodies (Pydantic v2). Unknown fields are rejected."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

Protocol = Literal["brain", "chest", "abdomen", "cta"]
Mobility = Literal["ambulatory", "wheelchair", "stretcher", "icu"]
Category = Literal["OPD", "IPD", "ICU", "ER", "TRANSFER"]
EmergencyType = Literal["stroke", "trauma", "pulmonary_embolism", "acute_abdomen"]
EmergencySource = Literal["ed", "ems", "referral"]
ROOM_ID = r"^CT-[0-9A-Z]{1,5}$"  # CT-1 and CT-2 always; a department may add more (POST /machines)
MachineId = Annotated[str, Field(pattern=ROOM_ID)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(Strict):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6, max_length=72)
    # "cookie": the browser UI; the token goes into an HttpOnly cookie and only a CSRF token is returned.
    # "token" (default): scripts and API clients get the bearer token in the body, as before.
    session: Literal["token", "cookie"] = "token"


class UserCreate(Strict):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-z0-9._-]+$")
    full_name: str = Field(min_length=2, max_length=120)
    role: Literal["admin", "radiologist", "radiologic_technologist", "nurse", "er_staff", "transfer_coordinator", "analyst"]
    password: str = Field(min_length=10, max_length=72)
    hospital_code: str = "HOSP-B"


class UserUpdate(Strict):
    role: Literal["admin", "radiologist", "radiologic_technologist", "nurse", "er_staff", "transfer_coordinator",
                  "analyst"] | None = None
    is_active: bool | None = None
    full_name: str | None = Field(default=None, min_length=2, max_length=120)


class PatientCreate(Strict):
    category: Category
    mobility: Mobility = "ambulatory"
    isolation: bool = False
    age_band: Literal["18-29", "30-39", "40-49", "50-59", "60-69", "70-79", "80+"] = "50-59"
    sex: Literal["F", "M", "O", "U"] = "U"  # female, male, other, unknown (FHIR administrative-gender)
    # Unanswered questions stay None ("not known"); they are never defaulted to "No" or a typical weight.
    weight_kg: float | None = Field(default=None, gt=0, lt=400)
    egfr: float | None = Field(default=None, ge=0, le=200)
    egfr_recent: bool | None = None
    contrast_allergy: bool | None = None
    iv_in_situ: bool | None = None
    clinical_note: str | None = Field(default=None, max_length=300)


class PatientUpdate(Strict):
    mobility: Mobility | None = None
    isolation: bool | None = None
    weight_kg: float | None = Field(default=None, gt=0, lt=400)
    egfr: float | None = Field(default=None, ge=0, le=200)
    egfr_recent: bool | None = None
    contrast_allergy: bool | None = None
    iv_in_situ: bool | None = None
    clinical_note: str | None = Field(default=None, max_length=300)


class ExamCreate(Strict):
    patient_id: int
    protocol: Protocol
    contrast: bool = False
    appointment_minute: float | None = Field(default=None, ge=0, le=24 * 60)


class PriorityUpdate(Strict):
    priority: int = Field(ge=1, le=3)
    reason: str = Field(min_length=3, max_length=200)
    expected_row_version: int | None = None


class MachineStatusUpdate(Strict):
    status: Literal["available", "down", "maintenance"]
    reason: str | None = Field(default=None, max_length=200)
    expected_minutes: float | None = Field(default=None, gt=0, le=24 * 60)
    expected_row_version: int | None = None


class CapabilityUpdate(Strict):
    protocol: Protocol
    supported: bool = True
    contrast_supported: bool = True
    setup_extra_min: float = Field(default=0.0, ge=0, le=30)
    preferred: bool = False


class OptimizeRequest(Strict):
    reason: str = Field(default="Manual re-optimisation", min_length=3, max_length=200)
    quantile: Literal["p50", "p80", "p90"] | None = None
    batching: bool = False


class ApproveRequest(Strict):
    expected_active_version: int = Field(ge=0)
    comment: str | None = Field(default=None, max_length=300)


class RejectRequest(Strict):
    reason: str = Field(min_length=3, max_length=300)


class RollbackRequest(Strict):
    expected_active_version: int = Field(ge=0)
    reason: str = Field(min_length=3, max_length=300)


class _Arrival(Strict):
    """At the ED door now, or announced before arrival (pre-alert), with what is known of CT readiness.

    Each readiness field accepts True (confirmed done), False (confirmed not done) or None (not known yet —
    planned conservatively as pending ED preparation until staff confirm it).
    """

    eta_min: float | None = Field(default=None, gt=0, le=180, description="Pre-alert: expected arrival in minutes")
    source: EmergencySource | None = Field(default=None, description="ed (at the door), ems or referral (pre-alert)")
    iv_in_situ: bool | None = True
    contrast_screened: bool | None = True
    egfr_available: bool | None = True


class EmergencyCreate(_Arrival):
    emergency_type: EmergencyType
    mobility: Mobility = "stretcher"
    weight_kg: float | None = Field(default=None, gt=0, lt=400)  # None: not known yet
    isolation: bool = False
    note: str | None = Field(default=None, max_length=200)
    force_machine: MachineId | None = None


class EmergencyWhatIf(_Arrival):
    emergency_type: EmergencyType
    mobility: Mobility = "stretcher"
    weight_kg: float = Field(default=75.0, gt=0, lt=400)


class EmergencyEta(Strict):
    eta_min: float = Field(gt=0, le=180)


class EmergencyReadiness(Strict):
    action: Literal["done", "waive"] = "done"
    note: str | None = Field(default=None, max_length=200)


class EmergencyStandDown(Strict):
    reason: str = Field(min_length=3, max_length=200)


Pathway = Literal["stroke", "trauma", "pulmonary_embolism", "acute_abdomen", "referral_urgent", "referral_semi_urgent"]


class ReadinessRuleIn(Strict):
    await_egfr: StrictBool = Field(description="a contrast scan waits for a kidney-function result when none is known")
    hold_until: Literal["reported", "checked"] = Field(
        description="items count once reported, or only once checked against the original document")


class DepartmentSettingsUpdate(Strict):
    opening_min: float | None = Field(default=None, ge=0, le=24 * 60)
    closing_min: float | None = Field(default=None, ge=0, le=24 * 60)
    door_to_ct_target_min: float | None = Field(default=None, gt=0, le=240)
    ct_within_target_min: float | None = Field(default=None, gt=0, le=240)
    idle_signout_min: int | None = Field(default=None, ge=5, le=120, description="sign shared computers out after this idle time")
    approval_escalate_min: int | None = Field(default=None, ge=1, le=30,
                                              description="repeat the alert each time an emergency routing has waited this long for approval")
    readiness_rules: dict[Pathway, ReadinessRuleIn] | None = Field(default=None, description="only the pathways to change")
    iv_request_text: str | None = Field(default=None, max_length=120, description="'' clears it")
    expected_version: int | None = None


class EmergencyPreview(Strict):
    force_machine: MachineId | None = None


AcceptanceChannel = Literal["phone", "teleconsult", "line", "moph_refer", "in_person", "other"]


class _EventTiming(Strict):
    """Separates when an operational event actually happened from when it was recorded in the system."""

    happened_at: datetime | None = Field(default=None, description="ISO-8601 timestamp with timezone when the event occurred")
    happened_at_minute: float | None = Field(
        default=None, ge=0, le=24 * 60, description="Service-day minute (0..1440) when the event occurred"
    )


class TransferCreate(_EventTiming):
    referring_code: str = Field(pattern=r"^HOSP-[A-Z]$")
    protocol: Protocol
    contrast: bool = False
    mobility: Mobility = "stretcher"
    urgency: Literal["urgent", "semi_urgent"] = "semi_urgent"
    clinical_summary: str | None = Field(default=None, max_length=300)
    weight_kg: float | None = Field(default=None, gt=0, lt=400)
    iv_in_situ: bool | None = None
    egfr: float | None = Field(default=None, ge=0, le=200)
    egfr_recent: bool | None = None
    departure_in_min: float = Field(default=25.0, ge=0, le=600)
    pre_registered: bool = True


class TransferAccept(_EventTiming):
    accepting_physician: str = Field(
        min_length=2, max_length=120, description="Name of the receiving-hospital physician who approved acceptance"
    )
    channel: AcceptanceChannel | None = "phone"
    note: str | None = Field(default=None, max_length=200)

    @field_validator("accepting_physician")
    @classmethod
    def _clean_physician(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 2:
            raise ValueError("accepting_physician must contain at least 2 non-whitespace characters")
        return cleaned


class TransferEventTime(_EventTiming):
    note: str | None = Field(default=None, max_length=200)


class TransferArrive(_EventTiming):
    note: str | None = Field(default=None, max_length=200)


class TransferEtaUpdate(_EventTiming):
    eta_min: float = Field(gt=0, le=720, description="Expected arrival in minutes from now")
    note: str | None = Field(default=None, max_length=200)


class TransferCancel(_EventTiming):
    reason: str = Field(min_length=3, max_length=200)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 3:
            raise ValueError("reason must contain at least 3 non-whitespace characters")
        return cleaned


class MachineSourceUpdate(Strict):
    source: Literal["simulation", "modality"]


class RoomRelease(Strict):
    """Staff confirm a scanner-driven room is free although its scanner never reported the end."""

    exam_id: int | None = Field(None, description="Who the room shows (null for an unscheduled procedure); "
                                                  "refused if the room has changed since")
    outcome: Literal["scanned", "not_scanned"] = Field(
        "scanned", description="scanned: the scan was done; not_scanned: the patient left unscanned and goes back "
                               "to the queue")


class RoomCreate(Strict):
    """A new CT room: it takes the capabilities and speed of its lane's reference room (CT-1 fast-track, CT-2
    complex); its local facts (ED transport, staff, injector, weight limit, ICU) are edited afterwards."""
    id: str = Field(pattern=ROOM_ID)
    name: str = Field(min_length=3, max_length=80)
    lane: Literal["fast_track", "complex"]
    ae_title: str = Field(pattern=r"^[A-Z0-9_]{1,16}$", description="the scanner's DICOM AE title")


class MachineSettingsUpdate(Strict):
    """A room's local facts, which differ between hospitals and feed emergency routing and planning."""

    expected_row_version: int = Field(description="the machine row version the change is based on (409 if stale)")
    transport_from_ed_min: float | None = Field(None, ge=0, le=30, description="ED to this room, minutes")
    staff_ready: bool | None = Field(None, description="CT staff on site (false: called in for an emergency)")
    injector_prime_min: float | None = Field(None, ge=0, le=10, description="contrast injector priming, minutes")
    max_weight_kg: float | None = Field(None, ge=80, le=350, description="table weight limit")
    icu_capable: bool | None = Field(None, description="ventilated / ICU patients can be scanned here")


class CalibrationImport(Strict):
    """Past CT room times exported by the department (CSV text, no identifiers)."""

    csv: str = Field(min_length=10, max_length=2_000_000, description="CSV with date, protocol, contrast, "
                                                                      "room_minutes (optional: time, machine, category, mobility, weight_kg)")
    note: str | None = Field(None, max_length=300, description="where the data came from, e.g. 'RIS export Oct–Nov'")


class TrafficReport(Strict):
    delay_min: float = Field(gt=0, le=90)


class DurationRequest(Strict):
    exam_id: int | None = None
    protocol: Protocol | None = None
    contrast: bool = False
    mobility: Mobility = "ambulatory"
    category: Category = "OPD"
    isolation: bool = False
    machine_id: MachineId | None = None
    iv_in_room: bool = False
    emergency_type: EmergencyType | None = None
    prior_room_min: float | None = Field(default=None, gt=0, le=240)
    weight_kg: float | None = Field(default=None, gt=0, lt=400)

    @field_validator("protocol")
    @classmethod
    def _p(cls, v):  # noqa: ANN001, ANN206
        return v


class EtaRequest(Strict):
    transfer_id: int | None = None
    distance_km: float | None = Field(default=None, gt=0, le=500)
    progress_km: float = Field(default=0.0, ge=0)
    departed_minutes_ago: float | None = Field(default=None, ge=0, le=600)
    planned_departure_in_min: float = Field(default=0.0, ge=0, le=600)
    observed_speed_kmh: float | None = Field(default=None, gt=0, le=200)
    reported_delay_min: float = Field(default=0.0, ge=0, le=120)
    pre_registered: bool = True
    contrast: bool = False
    iv_in_situ: bool = False


class TrainRequest(Strict):
    algorithm: Literal["sklearn_hgb", "lightgbm", "catboost"] = "sklearn_hgb"
    samples: int = Field(default=3000, ge=300, le=50000)
    seed: int = 7
    activate: bool = False
    include_operational_history: bool = True


class BatchingRequest(Strict):
    apply_as_proposal: bool = False


class ShadowRun(Strict):
    mode: Literal["live_snapshot", "day_replay"] = "live_snapshot"
    strategy: Literal["balanced", "throughput", "patient_first", "batching", "greedy"] = "balanced"
    prep_bay: bool = True
    lane_splitting: bool = True
    eta_sync: bool = True


class SimulateRequest(Strict):
    n_patients: int = Field(default=95, ge=20, le=400)
    emergencies: int = Field(default=4, ge=0, le=30)
    prep_bay: bool = True
    lane_splitting: bool = True
    eta_sync: bool = True
    seed: int = Field(default=9520, ge=0, le=2**31 - 1)
    contrast_bias: float = Field(default=0.0, ge=-0.5, le=0.5)
    include_records: bool = False


class BenefitRunRequest(Strict):
    days: int = Field(default=50, ge=2, le=200, description="synthetic days per scenario")
    first_seed: int = Field(default=1001, ge=1, le=10**9, description="seeds first_seed .. first_seed+days-1")


class SpeedRequest(Strict):
    speed: float = Field(gt=0, le=600, description="simulated seconds per real second")


class AdvanceRequest(Strict):
    minutes: float = Field(gt=0, le=240)


class ResetRequest(Strict):
    scenario: Literal["normal", "high_volume", "uneven", "emergency_case1", "emergency_case2", "multi_emergency",
                      "delayed_transfer", "machine_downtime", "prealert", "shadow"] = "normal"
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    n_patients: int | None = Field(default=None, ge=10, le=400)
    start_minute: float | None = Field(default=None, ge=8 * 60, le=19 * 60)
    running: bool | None = None


class LaneAssistRequest(Strict):
    enabled: bool


class MessageSent(_EventTiming):
    channel: Literal["line", "phone", "radio", "paper", "moph_refer"]


class ReplyText(Strict):
    text: str = Field(min_length=1, max_length=4000)


class ReplySave(ReplyText):
    confirm: list[Literal["prev_contrast_reaction", "kidney_risk", "egfr", "iv_line", "weight", "outside_imaging"]] = \
        Field(default_factory=list, max_length=6)
    departed_confirmed: bool = False
