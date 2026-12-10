"""Tests for structural and event-level capability assessment."""

import json
from pathlib import Path

import pytest

from core.capabilities.structural import (
    assess_structural_capabilities,
)

from core.models.capabilities import (
    Capability,
    EvidenceStatus,
    EvidenceUnit,
    ImplementationStatus,
)

from core.models.event_log import CanonicalEventLog

from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)

from core.services.ingestion_service import (
    IngestionResult,
    IngestionStage,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples/event_logs"

SEQUENCE_CAPABILITIES = (
    Capability.FREQUENCY_DFG,
    Capability.PROCESS_VARIANTS,
    Capability.INTER_EVENT_GAPS,
)


def make_event(index=0, **overrides):

    event = {
        "case_id": "P001",
        "activity": "Cutting",
        "timestamp": "2026-10-01T08:00:00Z",
        "source_event_index": index,
    }

    event.update(overrides)

    return event


def make_ingestion(
    events,
    *,
    issues=(),
    semantics="completion",
):

    metadata = json.loads(
        (EXAMPLES / "canonical_log.json").read_text(
            encoding="utf-8"
        )
    )["metadata"]

    metadata["timestamp_semantics"] = semantics

    log = CanonicalEventLog.model_validate({
        "metadata": metadata,
        "events": events,
    })

    return IngestionResult(
        stage=IngestionStage.COMPLETED,
        source_event_count=len(events),
        canonical_log=log,
        diagnostics=ValidationResult(
            issues=tuple(issues)
        ),
    )


def assessments(ingestion):

    return {
        item.capability: item
        for item in assess_structural_capabilities(
            ingestion
        )
    }


def assert_coverage(
    assessment,
    unit,
    eligible,
    denominator,
):

    assert assessment.coverage.unit == unit

    assert assessment.coverage.eligible_count == eligible

    assert assessment.coverage.denominator == denominator


def test_singleton_case():

    result = assessments(
        make_ingestion([make_event()])
    )

    for capability in (
        Capability.FREQUENCY_DFG,
        Capability.INTER_EVENT_GAPS,
    ):
        entry = result[capability]

        assert entry.evidence_status == (
            EvidenceStatus.UNAVAILABLE
        )

        assert_coverage(
            entry,
            EvidenceUnit.ADJACENT_PAIR,
            0,
            0,
        )

        assert entry.coverage.coverage_ratio is None

    for capability in (
        Capability.PROCESS_VARIANTS,
        Capability.OBSERVED_CASE_SPAN,
    ):
        entry = result[capability]

        assert entry.evidence_status == (
            EvidenceStatus.AVAILABLE
        )

        assert_coverage(
            entry,
            EvidenceUnit.CASE,
            1,
            1,
        )


def test_pair_denominator_preserves_case_boundaries():

    ingestion = make_ingestion([
        make_event(0, case_id="P001"),
        make_event(
            1,
            case_id="P001",
            activity="Welding",
            timestamp="2026-10-01T08:10:00Z",
        ),
        make_event(
            2,
            case_id="P001",
            activity="Inspection",
            timestamp="2026-10-01T08:20:00Z",
        ),
        make_event(3, case_id="P002"),
        make_event(
            4,
            case_id="P002",
            activity="Inspection",
            timestamp="2026-10-01T08:20:00Z",
        ),
        make_event(5, case_id="P003"),
    ])

    result = assessments(ingestion)

    for capability in (
        Capability.FREQUENCY_DFG,
        Capability.INTER_EVENT_GAPS,
    ):
        entry = result[capability]

        assert_coverage(
            entry,
            EvidenceUnit.ADJACENT_PAIR,
            3,
            3,
        )

        assert entry.evidence_status == (
            EvidenceStatus.AVAILABLE
        )

    for capability in (
        Capability.PROCESS_VARIANTS,
        Capability.OBSERVED_CASE_SPAN,
    ):
        assert_coverage(
            result[capability],
            EvidenceUnit.CASE,
            3,
            3,
        )


def test_equal_timestamps_within_case_limit_sequences():

    ingestion = make_ingestion([
        make_event(0),
        make_event(1, activity="Welding"),
    ])

    result = assessments(ingestion)

    for capability in SEQUENCE_CAPABILITIES:
        entry = result[capability]

        assert entry.evidence_status == (
            EvidenceStatus.PARTIAL
        )

        assert entry.coverage.coverage_ratio == 1.0

        assert entry.limitations

    assert (
        result[Capability.OBSERVED_CASE_SPAN].evidence_status
        == EvidenceStatus.AVAILABLE
    )


def test_equal_timestamps_across_cases_are_not_ties():

    ingestion = make_ingestion([
        make_event(0, case_id="P001"),
        make_event(1, case_id="P002"),
    ])

    result = assessments(ingestion)

    variants = result[Capability.PROCESS_VARIANTS]

    assert variants.evidence_status == (
        EvidenceStatus.AVAILABLE
    )

    assert variants.limitations == ()

    assert_coverage(
        variants,
        EvidenceUnit.CASE,
        2,
        2,
    )

    assert (
        result[Capability.INTER_EVENT_GAPS].evidence_status
        == EvidenceStatus.UNAVAILABLE
    )


def test_nonadjacent_timestamp_ties_are_detected():

    ingestion = make_ingestion([
        make_event(0),
        make_event(
            1,
            timestamp="2026-10-01T08:10:00Z",
        ),
        make_event(2),
    ])

    result = assessments(ingestion)

    assert (
        result[Capability.FREQUENCY_DFG].evidence_status
        == EvidenceStatus.PARTIAL
    )


@pytest.mark.parametrize(
    "semantics",
    ["completion", "start", "lifecycle",
     "other_observed", "unknown"],
)
def test_observed_gap_does_not_require_completion_semantics(
    semantics,
):

    ingestion = make_ingestion(
        [
            make_event(0),
            make_event(
                1,
                timestamp="2026-10-01T08:10:00Z",
            ),
        ],
        semantics=semantics,
    )

    result = assessments(ingestion)

    gap = result[Capability.INTER_EVENT_GAPS]

    assert gap.evidence_status == EvidenceStatus.AVAILABLE

    assert_coverage(
        gap,
        EvidenceUnit.ADJACENT_PAIR,
        1,
        1,
    )

    assert "not necessarily waiting" in gap.rationale


def test_potential_duplicates_limit_sequence_analysis():

    warning = ValidationIssue(
        code="POTENTIAL_DUPLICATE_OBSERVATION",
        message="Synthetic duplicate warning.",
        severity="warning",
        location=("records", 1),
    )

    ingestion = make_ingestion(
        [
            make_event(0),
            make_event(1),
        ],
        issues=(warning,),
    )

    result = assessments(ingestion)

    for capability in SEQUENCE_CAPABILITIES:
        entry = result[capability]

        assert entry.evidence_status == (
            EvidenceStatus.PARTIAL
        )

        assert any(
            "duplicate" in limitation.lower()
            for limitation in entry.limitations
        )

    assert_coverage(
        result[Capability.FREQUENCY_DFG],
        EvidenceUnit.ADJACENT_PAIR,
        1,
        1,
    )


def test_unrelated_warning_does_not_disable_event_analysis():

    warning = ValidationIssue(
        code="SOURCE_VALUE_MISSING",
        message="An optional resource value is missing.",
        severity="warning",
        location=("records", 1, "resource_id"),
    )

    ingestion = make_ingestion(
        [
            make_event(0),
            make_event(
                1,
                timestamp="2026-10-01T08:10:00Z",
            ),
        ],
        issues=(warning,),
    )

    result = assessments(ingestion)

    for capability in SEQUENCE_CAPABILITIES:
        assert result[capability].evidence_status == (
            EvidenceStatus.AVAILABLE
        )


def test_lifecycle_repetition_is_not_occurrence_repetition():

    ingestion = make_ingestion(
        [
            make_event(
                0,
                lifecycle="start",
                activity_instance_id="W01",
            ),
            make_event(
                1,
                lifecycle="complete",
                activity_instance_id="W01",
                timestamp="2026-10-01T08:10:00Z",
            ),
        ],
        semantics="lifecycle",
    )

    entry = assessments(
        ingestion
    )[Capability.OBSERVED_REPETITIONS]

    assert entry.evidence_status == EvidenceStatus.PARTIAL

    assert_coverage(
        entry,
        EvidenceUnit.EVENT,
        2,
        2,
    )

    assert any(
        "rework" in limitation
        for limitation in entry.limitations
    )


def test_repetition_analysis_does_not_require_actual_repetition():

    ingestion = make_ingestion([
        make_event(0, activity="Cutting"),
        make_event(
            1,
            activity="Inspection",
            timestamp="2026-10-01T08:10:00Z",
        ),
    ])

    entry = assessments(
        ingestion
    )[Capability.OBSERVED_REPETITIONS]

    assert entry.evidence_status == EvidenceStatus.PARTIAL

    assert entry.coverage.eligible_count == 2


def test_implementation_status_remains_not_implemented():

    result = assess_structural_capabilities(
        make_ingestion([
            make_event(0),
            make_event(
                1,
                timestamp="2026-10-01T08:10:00Z",
            ),
        ])
    )

    assert len(result) == 5

    assert all(
        item.implementation_status
        == ImplementationStatus.NOT_IMPLEMENTED
        for item in result
    )

    assert all(
        not item.can_execute
        for item in result
    )


def test_structural_assessment_is_deterministic_and_non_mutating():

    ingestion = make_ingestion([
        make_event(0),
        make_event(1),
        make_event(2, case_id="P002"),
    ])

    before = ingestion.model_dump_json()

    first = assess_structural_capabilities(ingestion)

    second = assess_structural_capabilities(ingestion)

    assert first == second

    assert tuple(
        item.model_dump_json()
        for item in first
    ) == tuple(
        item.model_dump_json()
        for item in second
    )

    assert ingestion.model_dump_json() == before


@pytest.mark.parametrize(
    "stage",
    [
        IngestionStage.INPUT_VALIDATION,
        IngestionStage.CONFIRMATION,
        IngestionStage.AUTHORIZATION,
        IngestionStage.SOURCE_READING,
        IngestionStage.NORMALIZATION,
    ],
)
def test_failed_ingestion_is_rejected(stage):

    result = IngestionResult(
        stage=stage,
        source_event_count=(
            2
            if stage == IngestionStage.NORMALIZATION
            else None
        ),
        diagnostics=ValidationResult(
            issues=(
                ValidationIssue(
                    code="SYNTHETIC_INGESTION_FAILURE",
                    message="Synthetic failure.",
                ),
            ),
        ),
    )

    with pytest.raises(
        ValueError,
        match="successful ingestion",
    ):
        assess_structural_capabilities(result)


@pytest.mark.parametrize(
    "invalid_input",
    [None, {}, "invalid"],
)
def test_invalid_assessment_input(invalid_input):

    with pytest.raises(TypeError):
        assess_structural_capabilities(invalid_input)
