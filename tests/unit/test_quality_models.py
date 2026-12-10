"""Domain invariant tests for quality assessment models."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.models.quality import (
    CanonicalField,
    FieldCompleteness,
    ObservationCounts,
    QualityProvenance,
    QualityReport,
    MANDATORY_FIELDS,
)

from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)


ROOT = Path(__file__).resolve().parents[2]


def provenance_payload():

    metadata = json.loads(
        (
            ROOT
            / "examples/event_logs/canonical_log.json"
        ).read_text(encoding="utf-8")
    )["metadata"]

    return {
        "quality_report_ref": metadata["quality_report_ref"],
        "canonical_schema_version": metadata["schema_version"],
        "input_sha256": metadata["input_sha256"],
        "source_format": metadata["source_format"],
        "case_notion": metadata["case_notion"],
        "mapping_id": metadata["mapping_id"],
        "mapping_version": metadata["mapping_version"],
        "timestamp_semantics": metadata["timestamp_semantics"],
    }


def counts_payload():

    return {
        "input_event_count": 4,
        "normalized_event_count": 4,
        "excluded_event_count": 0,
        "case_count": 1,
        "activity_count": 4,
    }


def completeness_payload():

    return [
        {
            "field": field,
            "observation_count": 4,
            "present_count": (
                4 if field in MANDATORY_FIELDS else 0
            ),
            "missing_count": (
                0 if field in MANDATORY_FIELDS else 4
            ),
        }
        for field in CanonicalField
    ]


def report_payload():

    return {
        "provenance": provenance_payload(),
        "counts": counts_payload(),
        "field_completeness": completeness_payload(),
        "ingestion_diagnostics": {"issues": []},
        "assessment_diagnostics": {"issues": []},
    }


# ---------------------------------------------------------
# Quality provenance
# ---------------------------------------------------------


def test_quality_provenance():

    result = QualityProvenance.model_validate(
        provenance_payload()
    )

    assert result.mapping_id == "mapping-example-001"

    assert result.mapping_version == 1

    assert result.source_format == "csv"

    assert result.canonical_schema_version == "0.1.0"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("quality_report_ref", ""),
        ("input_sha256", "invalid"),
        ("mapping_id", "   "),
        ("mapping_version", 0),
        ("mapping_version", True),
        ("source_format", "ocel"),
        ("case_notion", ""),
        ("timestamp_semantics", "inferred"),
        ("canonical_schema_version", "99.0.0"),
    ],
)
def test_invalid_provenance(field, value):

    data = provenance_payload()

    data[field] = value

    with pytest.raises(ValidationError):

        QualityProvenance.model_validate(data)


# ---------------------------------------------------------
# Observation counts
# ---------------------------------------------------------


def test_valid_observation_counts():

    counts = ObservationCounts.model_validate(
        counts_payload()
    )

    assert counts.input_event_count == 4

    assert counts.normalized_event_count == 4

    assert counts.excluded_event_count == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("input_event_count", 0),
        ("input_event_count", -1),
        ("normalized_event_count", 0),
        ("normalized_event_count", 3),
        ("normalized_event_count", 5),
        ("excluded_event_count", 1),
        ("excluded_event_count", -1),
        ("case_count", 0),
        ("case_count", 5),
        ("activity_count", 0),
        ("activity_count", 5),
        ("input_event_count", True),
        ("normalized_event_count", 4.0),
        ("case_count", "1"),
    ],
)
def test_invalid_observation_counts(field, value):

    data = counts_payload()

    data[field] = value

    with pytest.raises(ValidationError):

        ObservationCounts.model_validate(data)


# ---------------------------------------------------------
# Field completeness
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("present", "missing", "expected"),
    [
        (4, 0, 1.0),
        (3, 1, 0.75),
        (2, 2, 0.5),
        (1, 3, 0.25),
        (0, 4, 0.0),
    ],
)
def test_optional_field_completeness(
    present,
    missing,
    expected,
):

    result = FieldCompleteness(
        field=CanonicalField.RESOURCE_ID,
        observation_count=4,
        present_count=present,
        missing_count=missing,
    )

    assert result.completeness_ratio == expected


@pytest.mark.parametrize(
    "field",
    list(MANDATORY_FIELDS),
)
def test_mandatory_fields_cannot_be_missing(field):

    with pytest.raises(ValidationError):

        FieldCompleteness(
            field=field,
            observation_count=4,
            present_count=3,
            missing_count=1,
        )


@pytest.mark.parametrize(
    ("total", "present", "missing"),
    [
        (4, 3, 0),
        (4, 4, 1),
        (4, -1, 5),
        (4, 5, -1),
        (0, 0, 0),
        (4, True, 3),
        (4, 2.0, 2),
    ],
)
def test_invalid_completeness_counts(
    total,
    present,
    missing,
):

    with pytest.raises(ValidationError):

        FieldCompleteness(
            field=CanonicalField.RESOURCE_ID,
            observation_count=total,
            present_count=present,
            missing_count=missing,
        )


def test_unknown_canonical_field_is_rejected():

    with pytest.raises(ValidationError):

        FieldCompleteness(
            field="inferred_waiting_time",
            observation_count=4,
            present_count=4,
            missing_count=0,
        )


# ---------------------------------------------------------
# Complete report
# ---------------------------------------------------------


def test_valid_quality_report():

    report = QualityReport.model_validate(
        report_payload()
    )

    assert report.report_version == "0.1.0"

    assert len(report.field_completeness) == 9

    assert report.counts.normalized_event_count == 4


def test_duplicate_field_entries_are_rejected():

    data = report_payload()

    data["field_completeness"].append(
        data["field_completeness"][0]
    )

    with pytest.raises(ValidationError):

        QualityReport.model_validate(data)


def test_missing_field_entries_are_rejected():

    data = report_payload()

    data["field_completeness"].pop()

    with pytest.raises(ValidationError):

        QualityReport.model_validate(data)


def test_inconsistent_denominator_is_rejected():

    data = report_payload()

    data["field_completeness"][0].update({
        "observation_count": 5,
        "present_count": 5,
        "missing_count": 0,
    })

    with pytest.raises(ValidationError):

        QualityReport.model_validate(data)


def test_blocking_ingestion_diagnostic_is_rejected():

    data = report_payload()

    data["ingestion_diagnostics"] = ValidationResult(
        issues=(
            ValidationIssue(
                code="SYNTHETIC_INGESTION_ERROR",
                message="Synthetic blocking failure.",
            ),
        )
    )

    with pytest.raises(ValidationError):

        QualityReport.model_validate(data)


def test_ingestion_warnings_are_preserved():

    data = report_payload()

    data["ingestion_diagnostics"] = ValidationResult(
        issues=(
            ValidationIssue(
                code="TIMESTAMP_ORDER_AMBIGUITY",
                message="Synthetic warning.",
                severity="warning",
            ),
        )
    )

    report = QualityReport.model_validate(data)

    assert len(report.ingestion_diagnostics.warnings) == 1


def test_assessment_diagnostics_remain_separate():

    data = report_payload()

    data["assessment_diagnostics"] = ValidationResult(
        issues=(
            ValidationIssue(
                code="QUEUE_ENTRY_AFTER_START",
                message="Contradictory observed endpoints.",
                severity="warning",
            ),
        )
    )

    report = QualityReport.model_validate(data)

    assert report.ingestion_diagnostics.issues == ()

    assert len(report.assessment_diagnostics.warnings) == 1


def test_quality_report_does_not_infer_capabilities():

    report = QualityReport.model_validate(
        report_payload()
    )

    assert "capabilities" not in report.model_dump()

    assert "quality_score" not in report.model_dump()


def test_quality_report_round_trip():

    report = QualityReport.model_validate(
        report_payload()
    )

    restored = QualityReport.model_validate_json(
        report.model_dump_json()
    )

    assert restored == report


def test_unknown_report_fields_are_rejected():

    data = report_payload()

    data["quality_score"] = 0.95

    with pytest.raises(ValidationError):

        QualityReport.model_validate(data)


def test_unsupported_report_version_is_rejected():

    data = report_payload()

    data["report_version"] = "99.0.0"

    with pytest.raises(ValidationError):

        QualityReport.model_validate(data)


@pytest.mark.parametrize(
    ("component", "field", "value"),
    [
        ("report", "report_version", "0.1.0"),
        ("provenance", "mapping_version", 2),
        ("counts", "case_count", 2),
        ("completeness", "present_count", 0),
    ],
)
def test_quality_models_are_immutable(
    component,
    field,
    value,
):

    report = QualityReport.model_validate(
        report_payload()
    )

    targets = {
        "report": report,
        "provenance": report.provenance,
        "counts": report.counts,
        "completeness": report.field_completeness[0],
    }

    with pytest.raises(ValidationError):

        setattr(targets[component], field, value)
