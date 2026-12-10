"""Structured domain validation diagnostics for P05."""

from enum import StrEnum

from pydantic import ConfigDict, StrictStr

from core.models.common import (
    DomainModel,
    NonBlankString,
    NonNegativeInteger,
)


class ValidationSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class ValidationIssue(DomainModel):
    """Machine-readable validation diagnostic."""

    model_config = ConfigDict(frozen=True)

    code: NonBlankString
    message: NonBlankString

    severity: ValidationSeverity = ValidationSeverity.ERROR

    location: tuple[
        StrictStr | NonNegativeInteger, ...
    ] = ()


class ValidationResult(DomainModel):
    """Collection of validation diagnostics.

    Absence of errors does not establish authorization
    to perform an application operation.
    """

    model_config = ConfigDict(frozen=True)

    issues: tuple[ValidationIssue, ...] = ()

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        return tuple(
            issue for issue in self.issues
            if issue.severity == ValidationSeverity.ERROR
        )

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        return tuple(
            issue for issue in self.issues
            if issue.severity == ValidationSeverity.WARNING
        )

    @property
    def is_valid(self) -> bool:
        return not self.errors
