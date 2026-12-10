"""Tests for deterministic resolution of occurrence endpoints."""

from pathlib import Path
import runpy

import pytest

from core.capabilities.endpoint_resolution import (
    resolve_occurrence_evidence,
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


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests/unit/test_occurrence_grouping.py"
        )
    )


def resolve(helpers, events, **options):

    ingestion = helpers["make_ingestion"](
        events,
        **options,
    )

    return resolve_occurrence_evidence(ingestion)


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


def resolve_lifecycle(helpers, events):

    return resolve(
        helpers,
        events,
        semantics="lifecycle",
        correlation_rule=RULE,
    )


# ---------------------------------------------------------
# Valid endpoint evidence
# ---------------------------------------------------------


def test_inline_completion_evidence(helpers):

    event = helpers["event"]

    occurrence, = resolve(
        helpers,
        [
            event(
                0,
                start_timestamp="2026-10-01T07:50:00Z",
                queue_entry="2026-10-01T07:40:00Z",
            )
        ],
    )

    assert occurrence.source_event_indices == (0,)

    assert occurrence.waiting_status == "eligible"
    assert occurrence.processing_status == "eligible"

    assert occurrence.queue_entry.observations[0].field == (
        "queue_entry"
    )

    assert occurrence.start.observations[0].field == (
        "start_timestamp"
    )

    assert occurrence.completion.observations[0].field == (
        "timestamp"
    )


def test_lifecycle_occurrence_evidence(helpers):

    occurrence, = resolve_lifecycle(
        helpers,
        lifecycle_events(helpers),
    )

    assert occurrence.source_event_indices == (0, 1, 2)

    assert occurrence.activity_instance_id == "W01"

    assert occurrence.waiting_status == "eligible"
    assert occurrence.processing_status == "eligible"

    assert occurrence.queue_entry.observations[0].reference == (
        0, "timestamp"
    )

    assert occurrence.start.observations[0].reference == (
        1, "timestamp"
    )

    assert occurrence.completion.observations[0].reference == (
        2, "timestamp"
    )


def test_start_semantics_without_completion(helpers):

    event = helpers["event"]

    occurrence, = resolve(
        helpers,
        [
            event(
                0,
                queue_entry="2026-10-01T07:50:00Z",
                start_timestamp="2026-10-01T08:00:00Z",
            )
        ],
        semantics="start",
    )

    assert occurrence.start.status == "resolved"

    assert len(occurrence.start.observations) == 2

    assert occurrence.completion.status == "missing"

    assert occurrence.waiting_status == "eligible"

    assert occurrence.processing_status == "missing"


def test_concordant_inline_and_lifecycle_evidence(helpers):

    events = lifecycle_events(helpers)

    events[2].update({
        "queue_entry": "2026-10-01T08:00:00Z",
        "start_timestamp": "2026-10-01T08:01:00Z",
    })

    occurrence, = resolve_lifecycle(
        helpers,
        events,
    )

    assert occurrence.queue_entry.status == "resolved"

    assert occurrence.start.status == "resolved"

    assert len(occurrence.queue_entry.observations) == 2

    assert len(occurrence.start.observations) == 2

    assert len(occurrence.completion.observations) == 1

    assert occurrence.waiting_status == "eligible"

    assert occurrence.processing_status == "eligible"

    assert occurrence.association_ambiguities == ()


# ---------------------------------------------------------
# Conflicting evidence
# ---------------------------------------------------------


def test_conflicting_queue_evidence(helpers):

    events = lifecycle_events(helpers)

    events[2]["queue_entry"] = (
        "2026-10-01T08:01:00Z"
    )

    occurrence, = resolve_lifecycle(
        helpers,
        events,
    )

    assert occurrence.queue_entry.status == "ambiguous"

    assert occurrence.queue_entry.instant is None

    assert len(occurrence.queue_entry.observations) == 2

    assert occurrence.waiting_status == "ambiguous"

    assert occurrence.processing_status == "eligible"


def test_conflicting_start_evidence(helpers):

    events = lifecycle_events(helpers)

    events[2]["start_timestamp"] = (
        "2026-10-01T08:00:00Z"
    )

    occurrence, = resolve_lifecycle(
        helpers,
        events,
    )

    assert occurrence.start.status == "ambiguous"

    assert occurrence.start.instant is None

    assert occurrence.waiting_status == "ambiguous"

    assert occurrence.processing_status == "ambiguous"


@pytest.mark.parametrize(
    ("transition", "role", "index"),
    [
        ("queue_entry", "queue_entry", 0),
        ("start", "start", 1),
        ("complete", "completion", 2),
    ],
)
@pytest.mark.parametrize(
    "same_instant",
    [True, False],
)
def test_duplicate_primary_transitions(
    helpers,
    transition,
    role,
    index,
    same_instant,
):

    events = lifecycle_events(helpers)

    event = helpers["event"]

    timestamp = (
        events[index]["timestamp"]
        if same_instant
        else "2026-10-01T08:04:00Z"
    )

    # Distinct declared event identifiers ensure that
    # this test is not explained by potential duplicates.

    events[index]["event_id"] = "E001"

    events.append(
        event(
            3,
            event_id="E002",
            lifecycle=transition,
            activity_instance_id="W01",
            timestamp=timestamp,
        )
    )

    occurrence, = resolve_lifecycle(
        helpers,
        events,
    )

    evidence = getattr(occurrence, role)

    assert evidence.status == "ambiguous"

    assert evidence.instant is None

    assert len(evidence.observations) == 2

    assert (
        f"DUPLICATE_PRIMARY_{role.upper()}"
        in occurrence.association_ambiguities
    )

    assert occurrence.waiting_status == "ambiguous"

    assert occurrence.processing_status == "ambiguous"


# ---------------------------------------------------------
# Semantic restrictions
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "transition",
    [None, "unknown", "other"],
)
def test_unresolved_lifecycle_transition(
    helpers,
    transition,
):

    events = lifecycle_events(helpers)

    events.append(
        helpers["event"](
            3,
            lifecycle=transition,
            activity_instance_id="W01",
        )
    )

    occurrence, = resolve_lifecycle(
        helpers,
        events,
    )

    assert occurrence.source_event_indices == (0, 1, 2, 3)

    assert (
        "UNRESOLVED_LIFECYCLE_TRANSITION"
        in occurrence.association_ambiguities
    )

    assert occurrence.waiting_status == "ambiguous"

    assert occurrence.processing_status == "ambiguous"


@pytest.mark.parametrize(
    ("semantics", "transition"),
    [
        ("completion", "start"),
        ("start", "complete"),
    ],
)
def test_incompatible_primary_semantics(
    helpers,
    semantics,
    transition,
):

    occurrence, = resolve(
        helpers,
        [
            helpers["event"](
                0,
                activity_instance_id="W01",
                lifecycle=transition,
                start_timestamp="2026-10-01T07:50:00Z",
                queue_entry="2026-10-01T07:40:00Z",
            )
        ],
        semantics=semantics,
        correlation_rule=RULE,
    )

    assert (
        "INLINE_OBSERVATION_SEMANTICS_AMBIGUOUS"
        in occurrence.association_ambiguities
    )

    assert occurrence.completion.status == "missing"

    assert occurrence.waiting_status == "ambiguous"

    assert occurrence.processing_status == "ambiguous"


@pytest.mark.parametrize(
    "semantics",
    ["unknown", "other_observed"],
)
def test_unknown_primary_semantics(
    helpers,
    semantics,
):

    occurrence, = resolve(
        helpers,
        [
            helpers["event"](
                0,
                start_timestamp="2026-10-01T07:50:00Z",
                queue_entry="2026-10-01T07:40:00Z",
            )
        ],
        semantics=semantics,
    )

    assert occurrence.queue_entry.status == "resolved"

    assert occurrence.start.status == "resolved"

    assert occurrence.completion.status == "missing"

    assert occurrence.waiting_status == "ambiguous"

    assert occurrence.processing_status == "ambiguous"


# ---------------------------------------------------------
# Independent temporal eligibility
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("queue", "start", "waiting", "processing"),
    [
        (
            None,
            "2026-10-01T07:50:00Z",
            "missing",
            "eligible",
        ),
        (
            "2026-10-01T07:40:00Z",
            None,
            "missing",
            "missing",
        ),
        (
            "2026-10-01T07:55:00Z",
            "2026-10-01T07:50:00Z",
            "contradictory",
            "eligible",
        ),
        (
            "2026-10-01T07:40:00Z",
            "2026-10-01T08:15:00Z",
            "eligible",
            "contradictory",
        ),
        (
            "2026-10-01T08:00:00Z",
            "2026-10-01T08:00:00Z",
            "eligible",
            "eligible",
        ),
        (
            None,
            None,
            "missing",
            "missing",
        ),
    ],
)
def test_independent_temporal_eligibility(
    helpers,
    queue,
    start,
    waiting,
    processing,
):

    occurrence, = resolve(
        helpers,
        [
            helpers["event"](
                0,
                queue_entry=queue,
                start_timestamp=start,
            )
        ],
    )

    assert occurrence.waiting_status == waiting

    assert occurrence.processing_status == processing


# ---------------------------------------------------------
# Association limitations
# ---------------------------------------------------------


def test_lifecycle_without_correlation_rule(helpers):

    occurrences = resolve(
        helpers,
        lifecycle_events(helpers),
        semantics="lifecycle",
    )

    assert len(occurrences) == 3

    assert all(
        item.waiting_status == "ambiguous"
        and item.processing_status == "ambiguous"
        for item in occurrences
    )


def test_missing_identity_blocks_affected_associations(helpers):

    events = lifecycle_events(helpers)

    events.append(
        helpers["event"](
            3,
            lifecycle="start",
        )
    )

    occurrences = resolve_lifecycle(
        helpers,
        events,
    )

    assert len(occurrences) == 2

    assert sum(
        len(item.source_event_indices)
        for item in occurrences
    ) == 4

    assert all(
        item.waiting_status == "ambiguous"
        and item.processing_status == "ambiguous"
        for item in occurrences
    )


def test_potential_duplicate_occurrences(helpers):

    event = helpers["event"]

    values = {
        "timestamp": "2026-10-01T08:00:00Z",
        "start_timestamp": "2026-10-01T07:50:00Z",
        "queue_entry": "2026-10-01T07:40:00Z",
    }

    occurrences = resolve(
        helpers,
        [
            event(0, **values),
            event(1, **values),
        ],
    )

    assert len(occurrences) == 2

    assert all(
        "POTENTIAL_DUPLICATE_ASSOCIATION"
        in item.association_ambiguities
        for item in occurrences
    )

    assert all(
        item.waiting_status == "ambiguous"
        and item.processing_status == "ambiguous"
        for item in occurrences
    )


# ---------------------------------------------------------
# Provenance and reproducibility
# ---------------------------------------------------------


def test_endpoint_references_match_canonical_values(helpers):

    events = lifecycle_events(helpers)

    events[2].update({
        "queue_entry": "2026-10-01T08:00:00Z",
        "start_timestamp": "2026-10-01T08:01:00Z",
    })

    ingestion = helpers["make_ingestion"](
        events,
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    by_index = {
        event.source_event_index: event
        for event in ingestion.canonical_log.events
    }

    occurrence, = resolve_occurrence_evidence(
        ingestion
    )

    for endpoint in (
        occurrence.queue_entry,
        occurrence.start,
        occurrence.completion,
    ):

        for observation in endpoint.observations:

            source = by_index[
                observation.source_event_index
            ]

            assert observation.timestamp == getattr(
                source,
                observation.field.value,
            )

            assert source.case_id == occurrence.case_id

            assert source.activity == occurrence.activity

            assert source.activity_instance_id == (
                occurrence.activity_instance_id
            )


def test_resolution_is_deterministic_and_non_mutating(
    helpers,
):

    ingestion = helpers["make_ingestion"](
        list(reversed(lifecycle_events(helpers))),
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    before = ingestion.model_dump_json()

    first = resolve_occurrence_evidence(ingestion)

    second = resolve_occurrence_evidence(ingestion)

    assert first == second

    assert tuple(
        item.model_dump_json()
        for item in first
    ) == tuple(
        item.model_dump_json()
        for item in second
    )

    assert ingestion.model_dump_json() == before


def test_endpoint_resolution_preserves_case_boundaries(
    helpers,
):

    event = helpers["event"]

    occurrences = resolve_lifecycle(
        helpers,
        [
            event(
                0,
                case_id="P001",
                activity_instance_id="W01",
                lifecycle="start",
            ),
            event(
                1,
                case_id="P002",
                activity_instance_id="W01",
                lifecycle="complete",
            ),
        ],
    )

    assert len(occurrences) == 2

    assert all(
        item.processing_status == "missing"
        for item in occurrences
    )


# ---------------------------------------------------------
# Assessment boundary
# ---------------------------------------------------------


def test_missing_context_is_rejected(helpers):

    ingestion = helpers["make_ingestion"](
        [helpers["event"](0)],
        include_context=False,
    )

    with pytest.raises(
        ValueError,
        match="verified mapping context",
    ):

        resolve_occurrence_evidence(ingestion)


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

        resolve_occurrence_evidence(invalid)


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

        resolve_occurrence_evidence(ingestion)
