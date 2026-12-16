"""Domain errors mapped to HTTP responses in ``app.main``."""

from __future__ import annotations


class DomainError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class NotFound(DomainError):
    status_code = 404
    code = "not_found"


class Conflict(DomainError):
    status_code = 409
    code = "conflict"


class StaleSchedule(Conflict):
    code = "stale_schedule_version"


class SafetyViolation(DomainError):
    status_code = 422
    code = "safety_violation"


class ValidationFailed(DomainError):
    status_code = 422
    code = "validation_failed"


class Forbidden(DomainError):
    status_code = 403
    code = "forbidden"


class CsrfFailed(DomainError):
    status_code = 403
    code = "csrf_failed"
