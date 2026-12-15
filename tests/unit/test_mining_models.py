"""Shared analytical domain model tests for WP-M2-05."""

import json

import pytest

from pydantic import TypeAdapter, ValidationError

from core.models.capabilities import (
    EvidenceStatus,
    EvidenceUnit,
)

from core.models.mining import (
    AnalysisView,
    DurationSeconds,
    MetricSupport,
    MiningProvenance,
)


def provenance_payload():

    return {
        "quality_provenance": {
            "quality_report_ref": "quality-001",
            "canonical_schema_version": "0.1.0",
            "input_sha256": "a" * 64,
            "source_format": "csv",
            "case_notion": "production-order",
            "mapping_id": "mapping-001",
            "mapping_version": 1,
            "timestamp_semantics": "completion",
        },
        "capability_report_ref": "capability-001",
        "canonical_log_sha256": "b" * 64,
        "mapping_revision_fingerprint": "c" * 64,
        "view": "canonical_event",
        "algorithm_id": "frequency-dfg",
        "algorithm_version": "0.1.0",
    }


def support_payload(
    *,
    eligible=3,
    denominator=3,
    cases=2,
    status="available",
    unit="adjacent_pair",
    limitations=(),
):

    return {
        "coverage": {
            "unit": unit,
            "eligible_count": eligible,
            "denominator": denominator,
        },
        "distinct_case_count": cases,
        "evidence_status": status,
        "limitations": limitations,
    }


# =========================================================
# ANALYTICAL VIEW AND PROVENANCE
# =========================================================


@pytest.mark.parametrize(
    "view",
    [
        "canonical_event",
        "resolved_occurrence",
    ],
)
def test_supported_analysis_views(view):

    payload = provenance_payload()

    payload["view"] = view

    result = MiningProvenance.model_validate(payload)

    assert result.view == AnalysisView(view)

    assert result.quality_provenance.mapping_version == 1

    assert result.quality_provenance.input_sha256 == "a" * 64

    assert result.canonical_log_sha256 == "b" * 64

    assert result.mapping_revision_fingerprint == "c" * 64


def test_analysis_view_inventory():

    assert {
        item.value for item in AnalysisView
    } == {
        "canonical_event",
        "resolved_occurrence",
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("view", "inferred_occurrence"),
        ("capability_report_ref", ""),
        ("canonical_log_sha256", "invalid"),
        ("mapping_revision_fingerprint", "invalid"),
        ("algorithm_id", " "),
        ("algorithm_version", ""),
        (
            "canonical_log_fingerprint_version",
            "unknown-version",
        ),
        (
            "mapping_fingerprint_version",
            "unknown-version",
        ),
        ("unexpected_field", True),
    ],
)
def test_invalid_provenance_rejected(field, value):

    payload = provenance_payload()

    payload[field] = value

    with pytest.raises(ValidationError):

        MiningProvenance.model_validate(payload)


def test_invalid_nested_quality_provenance_rejected():

    payload = provenance_payload()

    payload["quality_provenance"]["mapping_version"] = 0

    with pytest.raises(ValidationError):

        MiningProvenance.model_validate(payload)


def test_provenance_defaults_and_round_trip():

    result = MiningProvenance.model_validate(
        provenance_payload()
    )

    assert result.canonical_log_fingerprint_version == (
        "p05:canonical-log:v1"
    )

    assert result.mapping_fingerprint_version == (
        "p05:mapping-revision:v1"
    )

    serialized = result.model_dump_json()

    restored = MiningProvenance.model_validate_json(
        serialized
    )

    assert restored == result

    assert restored.model_dump_json() == serialized

    with pytest.raises(ValidationError):

        result.algorithm_id = "modified"


# =========================================================
# TEMPORAL NUMERICAL DOMAIN
# =========================================================


@pytest.mark.parametrize(
    "value",
    [
        0,
        0.000003,
        9.0,
        315537897599.0,
    ],
)
def test_valid_duration_seconds(value):

    adapter = TypeAdapter(DurationSeconds)

    result = adapter.validate_python(value)

    assert type(result) is float

    assert result == value


@pytest.mark.parametrize(
    "value",
    [
        -1,
        -0.000001,
        float("nan"),
        float("inf"),
        float("-inf"),
        True,
        "3.0",
        None,
    ],
)
def test_invalid_duration_seconds(value):

    adapter = TypeAdapter(DurationSeconds)

    with pytest.raises(ValidationError):

        adapter.validate_python(value)


# =========================================================
# METRIC SUPPORT AND COVERAGE
# =========================================================


@pytest.mark.parametrize(
    (
        "eligible",
        "denominator",
        "cases",
        "status",
        "ratio",
    ),
    [
        (3, 3, 2, "available", 1.0),
        (2, 4, 2, "partial", 0.5),
        (2, 2, 1, "partial", 1.0),
        (2, None, 1, "partial", None),
        (0, 0, 0, "unavailable", None),
        (0, 4, 0, "unavailable", 0.0),
        (0, None, 0, "unavailable", None),
    ],
)
def test_valid_metric_support(
    eligible,
    denominator,
    cases,
    status,
    ratio,
):

    limitations = (
        ()
        if status == "available"
        else ("Restricted analytical evidence.",)
    )

    result = MetricSupport.model_validate(
        support_payload(
            eligible=eligible,
            denominator=denominator,
            cases=cases,
            status=status,
            limitations=limitations,
        )
    )

    assert result.eligible_count == eligible

    assert result.denominator == denominator

    assert result.distinct_case_count == cases

    assert result.evidence_status == EvidenceStatus(status)

    assert result.coverage_ratio == ratio


@pytest.mark.parametrize(
    "unit",
    [
        "event",
        "adjacent_pair",
        "occurrence",
        "case",
    ],
)
def test_supported_metric_evidence_units(unit):

    result = MetricSupport.model_validate(
        support_payload(
            unit=unit,
            cases=3,
        )
    )

    assert result.coverage.unit == EvidenceUnit(unit)


def test_resource_population_outside_initial_scope():

    with pytest.raises(
        ValidationError,
        match="Resource-count evidence",
    ):

        MetricSupport.model_validate(
            support_payload(unit="resource")
        )


@pytest.mark.parametrize(
    ("overrides", "expected_error"),
    [
        (
            {"cases": 4},
            "Distinct case count exceeds",
        ),
        (
            {"cases": 0},
            "requires contributing cases",
        ),
        (
            {"unit": "case", "cases": 2},
            "one eligible observation per contributing case",
        ),
        (
            {
                "eligible": 0,
                "denominator": 0,
                "cases": 0,
            },
            "complete nonempty known coverage",
        ),
        (
            {"denominator": None},
            "complete nonempty known coverage",
        ),
        (
            {"denominator": 4},
            "complete nonempty known coverage",
        ),
        (
            {
                "status": "partial",
                "limitations": (),
            },
            "requires explicit limitations",
        ),
        (
            {
                "eligible": 0,
                "cases": 0,
                "status": "partial",
                "limitations": ("No intervals.",),
            },
            "Partial metric evidence requires",
        ),
        (
            {
                "status": "unavailable",
                "limitations": ("No intervals.",),
            },
            "cannot contain eligible observations",
        ),
        (
            {
                "eligible": 0,
                "cases": 0,
                "status": "unavailable",
            },
            "requires explicit limitations",
        ),
        (
            {"denominator": 2},
            "exceeds the denominator",
        ),
    ],
)
def test_inconsistent_metric_support_rejected(
    overrides,
    expected_error,
):

    with pytest.raises(
        ValidationError,
        match=expected_error,
    ):

        MetricSupport.model_validate(
            support_payload(**overrides)
        )


def test_available_support_can_preserve_limitations():

    result = MetricSupport.model_validate(
        support_payload(
            limitations=(
                "Eligibility applies only to the assessed pair.",
            ),
        )
    )

    assert result.evidence_status == "available"

    assert result.coverage_ratio == 1.0

    assert len(result.limitations) == 1


def test_single_observation_is_valid_descriptive_support():

    result = MetricSupport.model_validate(
        support_payload(
            eligible=1,
            denominator=1,
            cases=1,
        )
    )

    assert result.evidence_status == "available"

    assert result.eligible_count == 1

    assert result.distinct_case_count == 1


def test_unknown_denominator_round_trip():

    result = MetricSupport.model_validate(
        support_payload(
            denominator=None,
            status="partial",
            limitations=(
                "Occurrence population cannot be established.",
            ),
        )
    )

    serialized = result.model_dump_json()

    payload = json.loads(serialized)

    assert payload["coverage"]["denominator"] is None

    assert result.coverage_ratio is None

    restored = MetricSupport.model_validate_json(
        serialized
    )

    assert restored == result


def test_metric_support_is_immutable():

    result = MetricSupport.model_validate(
        support_payload()
    )

    with pytest.raises(ValidationError):

        result.distinct_case_count = 1

    with pytest.raises(ValidationError):

        result.coverage.eligible_count = 1
