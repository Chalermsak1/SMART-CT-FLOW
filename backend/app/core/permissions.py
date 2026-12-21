"""Role-based permissions.

Clinical priorities and emergency schedule changes may only be set / approved
by authorised clinical staff. Analysts see pseudonymised, non-clinical data.
"""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    RADIOLOGIST = "radiologist"
    RADIOLOGIC_TECHNOLOGIST = "radiologic_technologist"
    NURSE = "nurse"
    ER_STAFF = "er_staff"
    TRANSFER_COORDINATOR = "transfer_coordinator"
    ANALYST = "analyst"


class Perm(StrEnum):
    READ_OPERATIONS = "operations:read"
    READ_CLINICAL = "clinical:read"  # restricted medical data (age, eGFR, clinical notes)
    MANAGE_PATIENTS = "patients:write"
    MANAGE_EXAMS = "exams:write"
    SET_PRIORITY = "exams:priority"
    OPERATE_QUEUE = "queue:operate"
    UPDATE_PREP = "prep:update"
    MANAGE_MACHINES = "machines:write"
    OPTIMIZE = "scheduler:optimize"
    APPROVE_SCHEDULE = "scheduler:approve"
    CREATE_EMERGENCY = "emergency:create"
    MANAGE_TRANSFERS = "transfers:write"
    RUN_ANALYTICS = "analytics:run"
    RUN_SHADOW = "shadow:run"
    TRAIN_MODELS = "ai:train"
    CONTROL_SIMULATION = "simulation:control"
    READ_AUDIT = "audit:read"
    MANAGE_DEPARTMENT = "department:settings"  # opening hours, emergency targets, adding/removing CT rooms
    # (a room's own settings and status: MANAGE_MACHINES)
    RECORD_READINESS = "readiness:record"  # record what was reported for the readiness card, with its source
    CHECK_READINESS = "readiness:check"  # check a reported item against the original document
    CLINICAL_DECISION = "clinical:decide"  # acknowledge a contrast risk or a difference; decide on outside imaging


_ALL = set(Perm)

ROLE_PERMISSIONS: dict[Role, set[Perm]] = {
    Role.ADMIN: _ALL,
    Role.RADIOLOGIST: {
        Perm.READ_OPERATIONS, Perm.READ_CLINICAL, Perm.MANAGE_EXAMS, Perm.SET_PRIORITY, Perm.OPTIMIZE,
        Perm.APPROVE_SCHEDULE, Perm.CREATE_EMERGENCY, Perm.RUN_ANALYTICS, Perm.RUN_SHADOW, Perm.READ_AUDIT,
        Perm.MANAGE_DEPARTMENT, Perm.RECORD_READINESS, Perm.CHECK_READINESS, Perm.CLINICAL_DECISION,
    },
    Role.RADIOLOGIC_TECHNOLOGIST: {
        Perm.READ_OPERATIONS, Perm.READ_CLINICAL, Perm.OPERATE_QUEUE, Perm.UPDATE_PREP, Perm.MANAGE_MACHINES,
        Perm.OPTIMIZE, Perm.APPROVE_SCHEDULE, Perm.CREATE_EMERGENCY, Perm.RUN_ANALYTICS, Perm.RUN_SHADOW,
        Perm.CONTROL_SIMULATION, Perm.RECORD_READINESS, Perm.CHECK_READINESS,
    },
    Role.NURSE: {Perm.READ_OPERATIONS, Perm.READ_CLINICAL, Perm.UPDATE_PREP, Perm.OPERATE_QUEUE, Perm.RECORD_READINESS,
                 Perm.CHECK_READINESS},
    Role.ER_STAFF: {Perm.READ_OPERATIONS, Perm.READ_CLINICAL, Perm.CREATE_EMERGENCY, Perm.MANAGE_PATIENTS, Perm.MANAGE_EXAMS,
                    Perm.RECORD_READINESS},
    Role.TRANSFER_COORDINATOR: {Perm.READ_OPERATIONS, Perm.READ_CLINICAL, Perm.MANAGE_TRANSFERS, Perm.MANAGE_PATIENTS,
                                Perm.RECORD_READINESS},
    Role.ANALYST: {Perm.READ_OPERATIONS, Perm.RUN_ANALYTICS, Perm.RUN_SHADOW, Perm.TRAIN_MODELS},
}


def has_perm(role: str, perm: Perm) -> bool:
    try:
        return perm in ROLE_PERMISSIONS[Role(role)]
    except ValueError:
        return False


# Notification audiences each role may read / receive over the WebSocket.
ROLE_AUDIENCES: dict[Role, set[str]] = {
    Role.ADMIN: {"staff", "opd", "ipd", "transfer", "er"},
    Role.RADIOLOGIST: {"staff", "er"},
    Role.RADIOLOGIC_TECHNOLOGIST: {"staff", "opd", "ipd", "er", "transfer"},
    Role.NURSE: {"staff", "opd", "ipd"},
    Role.ER_STAFF: {"staff", "er"},
    Role.TRANSFER_COORDINATOR: {"transfer"},
    Role.ANALYST: set(),
}


def audiences_for(role: str) -> set[str]:
    try:
        return ROLE_AUDIENCES[Role(role)]
    except ValueError:
        return set()
