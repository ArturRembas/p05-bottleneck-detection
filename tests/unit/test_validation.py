"""Tests for structured validation diagnostics."""

import pytest
from pydantic import ValidationError

from core.models.validation import (
    ValidationIssue,
    ValidationResult,
    ValidationSeverity,
)


def test_empty_result_is_valid():
    result = ValidationResult()

    assert result.is_valid
    assert result.errors == ()
    assert result.warnings == ()


def test_error_invalidates_result():
    issue = ValidationIssue(
        code="TEST_ERROR",
        message="Validation failed.",
    )

    result = ValidationResult(issues=[issue])

    assert not result.is_valid
    assert result.errors == (issue,)


def test_warning_does_not_invalidate_result():
    issue = ValidationIssue(
        code="TEST_WARNING",
        message="Additional review recommended.",
        severity=ValidationSeverity.WARNING,
    )

    result = ValidationResult(issues=[issue])

    assert result.is_valid
    assert result.warnings == (issue,)


def test_mixed_diagnostics():
    error = ValidationIssue(
        code="TEST_ERROR",
        message="Validation failed.",
    )

    warning = ValidationIssue(
        code="TEST_WARNING",
        message="Additional review recommended.",
        severity=ValidationSeverity.WARNING,
    )

    result = ValidationResult(
        issues=[error, warning]
    )

    assert not result.is_valid
    assert result.errors == (error,)
    assert result.warnings == (warning,)


def test_diagnostic_serialization():
    issue = ValidationIssue(
        code="INVALID_EVENT",
        message="Required field is invalid.",
        location=["events", 0, "timestamp"],
    )

    assert issue.model_dump(mode="json") == {
        "code": "INVALID_EVENT",
        "message": "Required field is invalid.",
        "severity": "error",
        "location": ["events", 0, "timestamp"],
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("code", ""),
        ("message", " "),
        ("severity", "unknown"),
        ("location", ["events", -1]),
    ],
)
def test_invalid_diagnostic(field, value):
    data = {
        "code": "TEST",
        "message": "Test message.",
    }

    data[field] = value

    with pytest.raises(ValidationError):
        ValidationIssue.model_validate(data)


def test_diagnostics_are_frozen():
    issue = ValidationIssue(
        code="TEST",
        message="Test message.",
    )

    with pytest.raises(ValidationError):
        issue.code = "MODIFIED"


def test_result_is_frozen():
    result = ValidationResult()

    with pytest.raises(ValidationError):
        result.issues = ()
