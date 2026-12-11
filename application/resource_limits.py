"""Trusted single-process retention limits; not a process memory or request quota."""
from dataclasses import dataclass, fields

from application.application_service_protocol import (
    ApplicationError, ApplicationErrorCode, ErrorDetail,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class RetentionLimits:
    max_datasets: int = 128
    max_mappings: int = 512
    max_analyses: int = 128
    max_artifact_bytes: int = 512 * 1024 * 1024
    max_sessions: int = 1024
    max_permissions: int = 8192
    max_approvals: int = 1024
    max_approval_bytes: int = 64 * 1024 * 1024
    max_grants: int = 4096

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if type(value) is not int or value <= 0:
                raise ValueError("Retention limits must be positive integers.")


def require_capacity(current: int, added: int, maximum: int) -> None:
    """Reject before mutation, inside the caller's existing write lock."""
    if current + added > maximum:
        message = "Runtime storage capacity exhausted."
        raise ApplicationError(ApplicationErrorCode.INTERNAL_ERROR, message,
            details=(ErrorDetail(issue=message,
                diagnostic_code="RESOURCE_CAPACITY_EXHAUSTED"),)) from None
