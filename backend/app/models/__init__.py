"""Import every model so Base.metadata is complete (Alembic, create_all)."""

from app.models.ai import ModelVersion, PredictionResult
from app.models.clinical import (
    CTMachine, CTProtocol, ExaminationOrder, MachineCapability, Patient, PerformedProcedureStep, PreparationTask,
    QueueEntry, ScanSession, SimTruth,
)
from app.models.ops import (
    AuditLog, DepartmentSettings, IdempotencyRecord, IntegrationMessage, Notification, OperationalEvent, ShadowResult, SimState,
)
from app.models.org import Hospital, RoleDef, User
from app.models.schedule import ScheduleApproval, ScheduleAssignment, ScheduleHead, SchedulePlan
from app.models.transfer import AmbulanceEvent, EmergencyCase, TransferCase

__all__ = [
    "AmbulanceEvent", "AuditLog", "CTMachine", "CTProtocol", "DepartmentSettings", "EmergencyCase", "ExaminationOrder", "Hospital",
    "IdempotencyRecord", "IntegrationMessage", "MachineCapability", "ModelVersion", "Notification",
    "OperationalEvent", "Patient", "PerformedProcedureStep", "PredictionResult", "PreparationTask", "QueueEntry", "RoleDef", "ScanSession",
    "ScheduleApproval", "ScheduleAssignment", "ScheduleHead", "SchedulePlan", "ShadowResult", "SimState", "SimTruth",
    "TransferCase", "User",
]
