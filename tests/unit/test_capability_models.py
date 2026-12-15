"""Domain invariant tests for analytical capability reports."""

import json
from pathlib import Path

import pytest

from pydantic import ValidationError

from core.models.capabilities import (
    Capability,
    CapabilityAssessment,
    CapabilityReport,
    EvidenceCoverage,
    EvidenceStatus,
    EvidenceUnit,
    ImplementationStatus,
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


def assessment_payload(**overrides):

    data = {
        "capability": "queue_waiting_time",
        "evidence_status": "available",
        "implementation_status": "not_implemented",
        "scope": "Observed service occurrences",
        "rationale": "Synthetic evidence assessment.",
        "limitations": (),
        "coverage": {
            "unit": "occurrence",
            "eligible_count": 10,
            "denominator": 10,
        },
    }

    data.update(overrides)

    return data


def report_payload():

    return {
        "capability_report_ref": "capability-test-001",
        "provenance": provenance_payload(),
        "assessments": [
            assessment_payload(
                capability=capability,
                evidence_status="unavailable",
                limitations=("Synthetic limitation.",),
                coverage=None,
            )
            for capability in Capability
        ],
    }


# ---------------------------------------------------------
# Evidence coverage
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("eligible", "denominator", "expected"),
    [
        (10, 10, 1.0),
        (7, 10, 0.7),
        (0, 10, 0.0),
        (0, 0, None),
        (7, None, None),
        (0, None, None),
    ],
)
def test_valid_coverage(
    eligible,
    denominator,
    expected,
):

    coverage = EvidenceCoverage(
        unit=EvidenceUnit.OCCURRENCE,
        eligible_count=eligible,
        denominator=denominator,
    )

    assert coverage.coverage_ratio == expected


@pytest.mark.parametrize(
    ("eligible", "denominator"),
    [
        (11, 10),
        (1, 0),
        (-1, 10),
        (0, -1),
        (True, 10),
        (1, True),
        (1.0, 10),
        (1, 10.0),
        ("1", 10),
    ],
)
def test_invalid_coverage(
    eligible,
    denominator,
):

    with pytest.raises(ValidationError):

        EvidenceCoverage(
            unit="occurrence",
            eligible_count=eligible,
            denominator=denominator,
        )


def test_unsupported_coverage_unit():

    with pytest.raises(ValidationError):

        EvidenceCoverage(
            unit="unknown_unit",
            eligible_count=1,
            denominator=1,
        )


# ---------------------------------------------------------
# Evidence and implementation independence
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "implementation", "expected"),
    [
        ("available", "implemented", True),
        ("available", "not_implemented", False),
        ("partial", "implemented", True),
        ("partial", "not_implemented", False),
        ("unavailable", "implemented", False),
        ("unavailable", "not_implemented", False),
    ],
)
def test_execution_availability(
    status,
    implementation,
    expected,
):

    assessment = CapabilityAssessment.model_validate(
        assessment_payload(
            evidence_status=status,
            implementation_status=implementation,
            coverage=None,
            limitations=(
                ()
                if status == "available"
                else ("Restricted evidence.",)
            ),
        )
    )

    assert assessment.can_execute is expected


@pytest.mark.parametrize(
    "status",
    ["partial", "unavailable"],
)
def test_restricted_status_requires_limitations(status):

    with pytest.raises(ValidationError):

        CapabilityAssessment.model_validate(
            assessment_payload(
                evidence_status=status,
                coverage=None,
                limitations=(),
            )
        )


# ---------------------------------------------------------
# Status and quantitative coverage consistency
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("eligible", "denominator"),
    [
        (7, 10),
        (0, 0),
        (0, 10),
        (10, None),
    ],
)
def test_available_requires_complete_known_coverage(
    eligible,
    denominator,
):

    with pytest.raises(ValidationError):

        CapabilityAssessment.model_validate(
            assessment_payload(
                coverage={
                    "unit": "occurrence",
                    "eligible_count": eligible,
                    "denominator": denominator,
                }
            )
        )


def test_available_with_full_coverage():

    assessment = CapabilityAssessment.model_validate(
        assessment_payload()
    )

    assert assessment.evidence_status == (
        EvidenceStatus.AVAILABLE
    )

    assert assessment.coverage.coverage_ratio == 1.0


@pytest.mark.parametrize(
    ("eligible", "denominator"),
    [
        (7, 10),
        (10, 10),
        (7, None),
    ],
)
def test_partial_with_explicit_limitation(
    eligible,
    denominator,
):

    assessment = CapabilityAssessment.model_validate(
        assessment_payload(
            evidence_status="partial",
            limitations=("Restricted interpretation.",),
            coverage={
                "unit": "occurrence",
                "eligible_count": eligible,
                "denominator": denominator,
            },
        )
    )

    assert assessment.evidence_status == EvidenceStatus.PARTIAL

    assert assessment.coverage.eligible_count == eligible


def test_partial_without_eligible_observations_is_rejected():

    with pytest.raises(ValidationError):

        CapabilityAssessment.model_validate(
            assessment_payload(
                evidence_status="partial",
                limitations=("Missing endpoint evidence.",),
                coverage={
                    "unit": "occurrence",
                    "eligible_count": 0,
                    "denominator": 10,
                },
            )
        )


@pytest.mark.parametrize(
    "denominator",
    [10, 0, None],
)
def test_unavailable_with_no_eligible_observations(
    denominator,
):

    assessment = CapabilityAssessment.model_validate(
        assessment_payload(
            evidence_status="unavailable",
            limitations=("No admissible occurrences.",),
            coverage={
                "unit": "occurrence",
                "eligible_count": 0,
                "denominator": denominator,
            },
        )
    )

    assert not assessment.can_execute


def test_unavailable_with_eligible_observations_is_rejected():

    with pytest.raises(ValidationError):

        CapabilityAssessment.model_validate(
            assessment_payload(
                evidence_status="unavailable",
                limitations=("Synthetic limitation.",),
                coverage={
                    "unit": "occurrence",
                    "eligible_count": 1,
                    "denominator": 10,
                },
            )
        )


# ---------------------------------------------------------
# Assessment contract
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("scope", ""),
        ("scope", "   "),
        ("rationale", ""),
        ("capability", "unsupported_capability"),
        ("evidence_status", "estimated"),
        ("implementation_status", "unknown"),
        ("limitations", ("",)),
    ],
)
def test_invalid_assessment_fields(field, value):

    with pytest.raises(ValidationError):

        CapabilityAssessment.model_validate(
            assessment_payload(**{field: value})
        )


# ---------------------------------------------------------
# Capability report
# ---------------------------------------------------------


def test_complete_capability_inventory():

    report = CapabilityReport.model_validate(
        report_payload()
    )

    assert len(report.assessments) == 12

    assert {
        item.capability
        for item in report.assessments
    } == set(Capability)


def test_duplicate_capabilities_are_rejected():

    data = report_payload()

    data["assessments"].append(
        data["assessments"][0]
    )

    with pytest.raises(ValidationError):

        CapabilityReport.model_validate(data)


def test_missing_capabilities_are_rejected():

    data = report_payload()

    data["assessments"].pop()

    with pytest.raises(ValidationError):

        CapabilityReport.model_validate(data)


def test_invalid_provenance_is_rejected():

    data = report_payload()

    data["provenance"]["input_sha256"] = "invalid"

    with pytest.raises(ValidationError):

        CapabilityReport.model_validate(data)


def test_empty_report_reference_is_rejected():

    data = report_payload()

    data["capability_report_ref"] = ""

    with pytest.raises(ValidationError):

        CapabilityReport.model_validate(data)


def test_unsupported_report_version_is_rejected():

    data = report_payload()

    data["report_version"] = "99.0.0"

    with pytest.raises(ValidationError):

        CapabilityReport.model_validate(data)


def test_unknown_report_fields_are_rejected():

    data = report_payload()

    data["bottleneck_score"] = 0.95

    with pytest.raises(ValidationError):

        CapabilityReport.model_validate(data)


def test_report_serialization_round_trip():

    report = CapabilityReport.model_validate(
        report_payload()
    )

    restored = CapabilityReport.model_validate_json(
        report.model_dump_json()
    )

    assert restored == report

    assert restored.model_dump_json() == (
        report.model_dump_json()
    )


def test_derived_properties_are_not_serialized():

    assessment = CapabilityAssessment.model_validate(
        assessment_payload()
    )

    payload = assessment.model_dump()

    assert "can_execute" not in payload

    assert "coverage_ratio" not in payload["coverage"]


@pytest.mark.parametrize(
    "component",
    ["report", "assessment", "coverage", "provenance"],
)
def test_capability_models_are_immutable(component):

    report = CapabilityReport.model_validate(
        report_payload()
    )

    assessment = CapabilityAssessment.model_validate(
        assessment_payload()
    )

    targets = {
        "report": (
            report,
            "report_version",
            "0.1.0",
        ),
        "assessment": (
            assessment,
            "scope",
            "Changed scope",
        ),
        "coverage": (
            assessment.coverage,
            "eligible_count",
            5,
        ),
        "provenance": (
            report.provenance,
            "mapping_version",
            2,
        ),
    }

    target, field, value = targets[component]

    with pytest.raises(ValidationError):

        setattr(target, field, value)
