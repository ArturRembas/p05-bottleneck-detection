"""Tests for processing and waiting capability assessment."""

from dataclasses import FrozenInstanceError
from pathlib import Path
import runpy

import pytest

from core.capabilities.temporal import (
    assess_temporal_capabilities,
)

from core.models.capabilities import (
    Capability,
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

RULE = "case_activity_instance"

QUEUE = "2026-10-01T07:40:00Z"

START = "2026-10-01T07:50:00Z"


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests/unit/test_occurrence_grouping.py"
        )
    )


def assess(helpers, events, **options):

    ingestion = helpers["make_ingestion"](
        events,
        **options,
    )

    return assess_temporal_capabilities(ingestion)


def by_capability(result):

    return {
        item.capability: item
        for item in result.assessments
    }


def assert_capability(
    result,
    capability,
    status,
    eligible,
    denominator,
    ratio,
):

    entry = by_capability(result)[capability]

    assert entry.evidence_status == status

    assert entry.coverage.unit == EvidenceUnit.OCCURRENCE

    assert entry.coverage.eligible_count == eligible

    assert entry.coverage.denominator == denominator

    assert entry.coverage.coverage_ratio == ratio

    assert entry.implementation_status == (
        ImplementationStatus.NOT_IMPLEMENTED
    )

    assert not entry.can_execute

    return entry


def processing(result, status, eligible, denominator, ratio):

    return assert_capability(
        result,
        Capability.PROCESSING_DURATION,
        status,
        eligible,
        denominator,
        ratio,
    )


def waiting(result, status, eligible, denominator, ratio):

    return assert_capability(
        result,
        Capability.QUEUE_WAITING_TIME,
        status,
        eligible,
        denominator,
        ratio,
    )


# ---------------------------------------------------------
# Complete and incomplete evidence
# ---------------------------------------------------------


def test_complete_inline_evidence(helpers):

    event = helpers["event"]

    result = assess(
        helpers,
        [
            event(
                0,
                start_timestamp=START,
                queue_entry=QUEUE,
            ),
            event(
                1,
                start_timestamp=START,
                queue_entry=QUEUE,
            ),
        ],
    )

    assert len(result.occurrences) == 2

    assert len(result.assessments) == 2

    processing(result, "available", 2, 2, 1.0)

    waiting(result, "available", 2, 2, 1.0)

    assert result.eligible_processing_occurrences == (
        result.occurrences
    )

    assert result.eligible_waiting_occurrences == (
        result.occurrences
    )


def test_independent_partial_coverage(helpers):

    event = helpers["event"]

    result = assess(
        helpers,
        [
            event(
                0,
                start_timestamp=START,
                queue_entry=QUEUE,
            ),
            event(
                1,
                start_timestamp=START,
            ),
            event(
                2,
                start_timestamp=START,
                queue_entry="2026-10-01T07:55:00Z",
            ),
            event(
                3,
                start_timestamp="2026-10-01T09:00:00Z",
                queue_entry=QUEUE,
            ),
            event(
                4,
                start_timestamp=START,
                queue_entry=QUEUE,
            ),
        ],
    )

    processing(result, "partial", 4, 5, 0.8)

    waiting(result, "partial", 3, 5, 0.6)

    assert tuple(
        item.source_event_indices
        for item in result.eligible_processing_occurrences
    ) == ((0,), (1,), (2,), (4,))

    assert tuple(
        item.source_event_indices
        for item in result.eligible_waiting_occurrences
    ) == ((0,), (3,), (4,))

    assert len(result.occurrences) == 5


def test_completion_only_is_unavailable(helpers):

    result = assess(
        helpers,
        [helpers["event"](0)],
    )

    first = processing(
        result, "unavailable", 0, 1, 0.0
    )

    second = waiting(
        result, "unavailable", 0, 1, 0.0
    )

    assert result.eligible_processing_occurrences == ()

    assert result.eligible_waiting_occurrences == ()

    assert any(
        "missing interval evidence" in item
        for item in first.limitations
    )

    assert any(
        "missing interval evidence" in item
        for item in second.limitations
    )


def test_start_semantics_supports_waiting_only(helpers):

    result = assess(
        helpers,
        [
            helpers["event"](
                0,
                queue_entry=QUEUE,
            )
        ],
        semantics="start",
    )

    processing(result, "unavailable", 0, 1, 0.0)

    waiting(result, "available", 1, 1, 1.0)


def test_zero_length_intervals_are_eligible(helpers):

    instant = "2026-10-01T08:00:00Z"

    result = assess(
        helpers,
        [
            helpers["event"](
                0,
                queue_entry=instant,
                start_timestamp=instant,
                timestamp=instant,
            )
        ],
    )

    processing(result, "available", 1, 1, 1.0)

    waiting(result, "available", 1, 1, 1.0)

    occurrence, = result.occurrences

    assert (
        occurrence.queue_entry.instant
        == occurrence.start.instant
        == occurrence.completion.instant
    )


# ---------------------------------------------------------
# Population uncertainty
# ---------------------------------------------------------


def test_unknown_denominator_preserves_valid_subset(helpers):

    event = helpers["event"]

    result = assess(
        helpers,
        [
            event(
                0,
                activity_instance_id="W01",
                start_timestamp=START,
                queue_entry=QUEUE,
            ),
            event(
                1,
                case_id="P002",
                start_timestamp=START,
                queue_entry=QUEUE,
            ),
        ],
        correlation_rule=RULE,
    )

    first = processing(
        result, "partial", 1, None, None
    )

    second = waiting(
        result, "partial", 1, None, None
    )

    assert len(result.occurrences) == 2

    assert len(result.eligible_processing_occurrences) == 1

    assert len(result.eligible_waiting_occurrences) == 1

    for entry in (first, second):

        assert any(
            "population" in item
            for item in entry.limitations
        )

        assert any(
            "ambiguous interval evidence" in item
            for item in entry.limitations
        )


@pytest.mark.parametrize(
    "semantics",
    ["unknown", "other_observed"],
)
def test_unestablished_semantics_do_not_invent_coverage(
    helpers,
    semantics,
):

    result = assess(
        helpers,
        [
            helpers["event"](
                0,
                start_timestamp=START,
                queue_entry=QUEUE,
            )
        ],
        semantics=semantics,
    )

    processing(result, "unavailable", 0, None, None)

    waiting(result, "unavailable", 0, None, None)


def test_uncorrelated_lifecycle_population_is_unknown(helpers):

    event = helpers["event"]

    result = assess(
        helpers,
        [
            event(
                0,
                lifecycle="start",
                activity_instance_id="W01",
            ),
            event(
                1,
                lifecycle="complete",
                activity_instance_id="W01",
            ),
        ],
        semantics="lifecycle",
    )

    assert len(result.occurrences) == 2

    processing(result, "unavailable", 0, None, None)

    waiting(result, "unavailable", 0, None, None)


# ---------------------------------------------------------
# Correlated evidence
# ---------------------------------------------------------


def lifecycle_events(helpers):

    event = helpers["event"]

    return [
        event(
            0,
            activity_instance_id="W01",
            lifecycle="queue_entry",
        ),
        event(
            1,
            activity_instance_id="W01",
            lifecycle="start",
        ),
        event(
            2,
            activity_instance_id="W01",
            lifecycle="complete",
        ),
    ]


def test_concordant_evidence_is_not_double_counted(helpers):

    events = lifecycle_events(helpers)

    events[2].update({
        "queue_entry": "2026-10-01T08:00:00Z",
        "start_timestamp": "2026-10-01T08:01:00Z",
    })

    result = assess(
        helpers,
        events,
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    occurrence, = result.occurrences

    assert len(occurrence.queue_entry.observations) == 2

    assert len(occurrence.start.observations) == 2

    assert occurrence.source_event_indices == (0, 1, 2)

    processing(result, "available", 1, 1, 1.0)

    waiting(result, "available", 1, 1, 1.0)


def test_conflicting_endpoint_preserves_known_population(
    helpers,
):

    events = lifecycle_events(helpers)

    events[2]["queue_entry"] = (
        "2026-10-01T08:01:00Z"
    )

    result = assess(
        helpers,
        events,
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    occurrence, = result.occurrences

    assert occurrence.association_ambiguities == ()

    first = processing(
        result, "available", 1, 1, 1.0
    )

    second = waiting(
        result, "unavailable", 0, 1, 0.0
    )

    assert any(
        "other interval" in item
        for item in first.limitations
    )

    assert any(
        "ambiguous interval evidence" in item
        for item in second.limitations
    )


def test_duplicate_transitions_prevent_known_population(
    helpers,
):

    events = lifecycle_events(helpers)

    events.append(
        helpers["event"](
            3,
            activity_instance_id="W01",
            lifecycle="complete",
        )
    )

    result = assess(
        helpers,
        events,
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    assert len(result.occurrences) == 1

    processing(result, "unavailable", 0, None, None)

    waiting(result, "unavailable", 0, None, None)


# ---------------------------------------------------------
# Independent contradictory intervals
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("queue", "start", "valid_capability"),
    [
        (
            "2026-10-01T07:55:00Z",
            START,
            Capability.PROCESSING_DURATION,
        ),
        (
            QUEUE,
            "2026-10-01T08:15:00Z",
            Capability.QUEUE_WAITING_TIME,
        ),
    ],
)
def test_contradiction_invalidates_only_dependent_interval(
    helpers,
    queue,
    start,
    valid_capability,
):

    result = assess(
        helpers,
        [
            helpers["event"](
                0,
                queue_entry=queue,
                start_timestamp=start,
            )
        ],
    )

    for entry in result.assessments:

        assert entry.coverage.denominator == 1

        if entry.capability == valid_capability:

            assert entry.evidence_status == "available"

            assert entry.coverage.eligible_count == 1

            assert any(
                "other interval" in item
                for item in entry.limitations
            )

        else:

            assert entry.evidence_status == "unavailable"

            assert entry.coverage.eligible_count == 0

            assert any(
                "contradictory interval evidence" in item
                for item in entry.limitations
            )


# ---------------------------------------------------------
# Provenance, reproducibility and boundaries
# ---------------------------------------------------------


def test_temporal_result_is_deterministic_and_non_mutating(
    helpers,
):

    ingestion = helpers["make_ingestion"](
        lifecycle_events(helpers),
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    before = ingestion.model_dump_json()

    first = assess_temporal_capabilities(ingestion)

    second = assess_temporal_capabilities(ingestion)

    assert first == second

    assert first.mapping_context == ingestion.mapping_context

    first.mapping_context.assert_matches_log(
        ingestion.canonical_log
    )

    assert ingestion.model_dump_json() == before

    with pytest.raises(FrozenInstanceError):

        first.occurrences = ()


def test_missing_context_is_rejected(helpers):

    ingestion = helpers["make_ingestion"](
        [helpers["event"](0)],
        include_context=False,
    )

    with pytest.raises(
        ValueError,
        match="verified mapping context",
    ):

        assess_temporal_capabilities(ingestion)


def test_invalid_context_binding_is_rejected(helpers):

    ingestion = helpers["make_ingestion"](
        [helpers["event"](0)],
    )

    payload = ingestion.canonical_log.model_dump(
        mode="json"
    )

    payload["events"][0]["activity"] = "Modified"

    changed_log = CanonicalEventLog.model_validate(
        payload
    )

    invalid = ingestion.model_copy(
        update={"canonical_log": changed_log}
    )

    with pytest.raises(
        ValueError,
        match="fingerprint does not match",
    ):

        assess_temporal_capabilities(invalid)


def test_failed_ingestion_is_rejected():

    ingestion = IngestionResult(
        stage=IngestionStage.CONFIRMATION,
        diagnostics=ValidationResult(
            issues=(
                ValidationIssue(
                    code="SYNTHETIC_FAILURE",
                    message="Synthetic failure.",
                ),
            ),
        ),
    )

    with pytest.raises(
        ValueError,
        match="successful ingestion",
    ):

        assess_temporal_capabilities(ingestion)


@pytest.mark.parametrize(
    "invalid_input",
    [None, {}, "invalid"],
)
def test_invalid_input_is_rejected(invalid_input):

    with pytest.raises(TypeError):

        assess_temporal_capabilities(invalid_input)
