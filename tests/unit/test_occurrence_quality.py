"""Tests for quality diagnostics on resolved occurrence evidence."""

from pathlib import Path
import runpy

import pytest

from core.capabilities.endpoint_resolution import (
    resolve_occurrence_evidence,
)

from core.quality.occurrence_consistency import (
    assess_occurrence_quality,
)


ROOT = Path(__file__).resolve().parents[2]

RULE = "case_activity_instance"

QUEUE = "2026-10-01T08:00:00Z"

START = "2026-10-01T08:10:00Z"

COMPLETE = "2026-10-01T08:25:00Z"


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests/unit/test_occurrence_grouping.py"
        )
    )


def lifecycle_events(helpers):

    event = helpers["event"]

    return [
        event(
            0,
            activity_instance_id="W01",
            lifecycle="queue_entry",
            timestamp=QUEUE,
        ),
        event(
            1,
            activity_instance_id="W01",
            lifecycle="start",
            timestamp=START,
        ),
        event(
            2,
            activity_instance_id="W01",
            lifecycle="complete",
            timestamp=COMPLETE,
        ),
    ]


def resolve(helpers, events, **options):

    ingestion = helpers["make_ingestion"](
        events,
        **options,
    )

    return resolve_occurrence_evidence(ingestion)


def resolve_lifecycle(helpers, events):

    return resolve(
        helpers,
        events,
        semantics="lifecycle",
        correlation_rule=RULE,
    )


def codes(diagnostics):

    return tuple(
        issue.code
        for issue in diagnostics.issues
    )


# ---------------------------------------------------------
# Valid and missing evidence
# ---------------------------------------------------------


def test_consistent_lifecycle_has_no_quality_warnings(
    helpers,
):

    occurrences = resolve_lifecycle(
        helpers,
        lifecycle_events(helpers),
    )

    diagnostics = assess_occurrence_quality(
        occurrences
    )

    assert diagnostics.issues == ()

    assert diagnostics.is_valid


def test_missing_optional_endpoints_are_not_quality_errors(
    helpers,
):

    occurrences = resolve(
        helpers,
        [helpers["event"](0)],
    )

    occurrence, = occurrences

    assert occurrence.processing_status == "missing"

    assert occurrence.waiting_status == "missing"

    diagnostics = assess_occurrence_quality(
        occurrences
    )

    assert diagnostics.issues == ()


# ---------------------------------------------------------
# Endpoint ambiguities
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "role", "value"),
    [
        (
            "queue_entry",
            "queue_entry",
            "2026-10-01T08:05:00Z",
        ),
        (
            "start_timestamp",
            "start",
            "2026-10-01T08:15:00Z",
        ),
    ],
)
def test_conflicting_endpoint_is_diagnosed(
    helpers,
    field,
    role,
    value,
):

    events = lifecycle_events(helpers)

    events[2][field] = value

    occurrences = resolve_lifecycle(
        helpers,
        events,
    )

    diagnostics = assess_occurrence_quality(
        occurrences
    )

    issue, = diagnostics.issues

    assert issue.code == (
        "OCCURRENCE_ENDPOINT_AMBIGUITY"
    )

    assert issue.location == (
        "records",
        0,
        "occurrence",
        role,
    )

    assert issue.severity.value == "warning"


@pytest.mark.parametrize(
    ("transition", "role", "index"),
    [
        ("queue_entry", "queue_entry", 0),
        ("start", "start", 1),
        ("complete", "completion", 2),
    ],
)
def test_duplicate_transition_reports_both_ambiguities(
    helpers,
    transition,
    role,
    index,
):

    events = lifecycle_events(helpers)

    events[index]["event_id"] = "E001"

    events.append(
        helpers["event"](
            3,
            event_id="E002",
            activity_instance_id="W01",
            lifecycle=transition,
            timestamp=events[index]["timestamp"],
        )
    )

    occurrences = resolve_lifecycle(
        helpers,
        events,
    )

    diagnostics = assess_occurrence_quality(
        occurrences
    )

    assert codes(diagnostics) == (
        "OCCURRENCE_ASSOCIATION_AMBIGUITY",
        "OCCURRENCE_ENDPOINT_AMBIGUITY",
    )

    assert diagnostics.issues[1].location[-1] == role

    assert diagnostics.is_valid


# ---------------------------------------------------------
# Association limitations
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "transition",
    [None, "unknown", "other"],
)
def test_unresolved_transition_is_diagnosed(
    helpers,
    transition,
):

    events = lifecycle_events(helpers)

    events.append(
        helpers["event"](
            3,
            activity_instance_id="W01",
            lifecycle=transition,
        )
    )

    occurrences = resolve_lifecycle(
        helpers,
        events,
    )

    diagnostics = assess_occurrence_quality(
        occurrences
    )

    assert codes(diagnostics) == (
        "OCCURRENCE_ASSOCIATION_AMBIGUITY",
    )


def test_missing_correlation_rule_is_diagnosed(helpers):

    occurrences = resolve(
        helpers,
        lifecycle_events(helpers),
        semantics="lifecycle",
    )

    diagnostics = assess_occurrence_quality(
        occurrences
    )

    assert len(occurrences) == 3

    assert codes(diagnostics) == (
        "OCCURRENCE_ASSOCIATION_AMBIGUITY",
        "OCCURRENCE_ASSOCIATION_AMBIGUITY",
        "OCCURRENCE_ASSOCIATION_AMBIGUITY",
    )


# ---------------------------------------------------------
# Temporal contradictions
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("queue", "start", "complete", "expected"),
    [
        (
            "2026-10-01T08:15:00Z",
            START,
            COMPLETE,
            (
                "OCCURRENCE_QUEUE_ENTRY_AFTER_START",
            ),
        ),
        (
            QUEUE,
            START,
            "2026-10-01T08:05:00Z",
            (
                "OCCURRENCE_COMPLETION_BEFORE_START",
            ),
        ),
        (
            "2026-10-01T08:30:00Z",
            None,
            COMPLETE,
            (
                "OCCURRENCE_QUEUE_ENTRY_AFTER_COMPLETION",
            ),
        ),
        (
            "2026-10-01T08:40:00Z",
            "2026-10-01T08:30:00Z",
            COMPLETE,
            (
                "OCCURRENCE_QUEUE_ENTRY_AFTER_START",
                "OCCURRENCE_COMPLETION_BEFORE_START",
                "OCCURRENCE_QUEUE_ENTRY_AFTER_COMPLETION",
            ),
        ),
        (
            START,
            START,
            START,
            (),
        ),
    ],
)
def test_correlated_temporal_consistency(
    helpers,
    queue,
    start,
    complete,
    expected,
):

    event = helpers["event"]

    events = []

    for index, role, timestamp in (
        (0, "queue_entry", queue),
        (1, "start", start),
        (2, "complete", complete),
    ):

        if timestamp is not None:

            events.append(
                event(
                    index,
                    activity_instance_id="W01",
                    lifecycle=role,
                    timestamp=timestamp,
                )
            )

    occurrences = resolve_lifecycle(
        helpers,
        events,
    )

    diagnostics = assess_occurrence_quality(
        occurrences
    )

    assert codes(diagnostics) == expected

    assert diagnostics.is_valid

    assert all(
        issue.severity.value == "warning"
        for issue in diagnostics.issues
    )


def test_uncertain_association_prevents_temporal_claims(
    helpers,
):

    occurrences = resolve(
        helpers,
        [
            helpers["event"](
                0,
                queue_entry=COMPLETE,
                start_timestamp=START,
            )
        ],
        semantics="unknown",
    )

    occurrence, = occurrences

    assert occurrence.association_ambiguities

    assert occurrence.queue_entry.instant is not None

    assert occurrence.start.instant is not None

    assert (
        occurrence.queue_entry.instant
        > occurrence.start.instant
    )

    diagnostics = assess_occurrence_quality(
        occurrences
    )

    # The numerical ordering exists, but an operational
    # occurrence-level interpretation is not established.

    assert codes(diagnostics) == (
        "OCCURRENCE_ASSOCIATION_AMBIGUITY",
    )


# ---------------------------------------------------------
# Provenance and reproducibility
# ---------------------------------------------------------


def test_diagnostics_use_group_anchor_without_raw_values(
    helpers,
):

    event = helpers["event"]

    occurrences = resolve_lifecycle(
        helpers,
        [
            event(
                8,
                activity_instance_id="sensitive-instance",
                lifecycle="queue_entry",
                timestamp="2026-10-01T08:15:00Z",
            ),
            event(
                2,
                activity_instance_id="sensitive-instance",
                lifecycle="complete",
                timestamp=COMPLETE,
            ),
            event(
                7,
                activity_instance_id="sensitive-instance",
                lifecycle="start",
                timestamp=START,
            ),
            event(
                9,
                case_id="P002",
                activity_instance_id="W02",
                lifecycle="complete",
                timestamp=COMPLETE,
            ),
        ],
    )

    assert len(occurrences) == 2

    assert occurrences[0].source_event_indices == (
        2, 7, 8
    )

    diagnostics = assess_occurrence_quality(
        occurrences
    )

    issue, = diagnostics.issues

    assert issue.code == (
        "OCCURRENCE_QUEUE_ENTRY_AFTER_START"
    )

    assert issue.location == (
        "records",
        2,
        "occurrence",
        "queue_entry",
    )

    assert "sensitive-instance" not in issue.message

    assert "2026-10-01" not in issue.message


def test_occurrence_quality_is_deterministic_and_non_mutating(
    helpers,
):

    events = lifecycle_events(helpers)

    events[0]["timestamp"] = (
        "2026-10-01T08:30:00Z"
    )

    occurrences = resolve_lifecycle(
        helpers,
        events,
    )

    before = tuple(
        item.model_dump_json()
        for item in occurrences
    )

    first = assess_occurrence_quality(occurrences)

    second = assess_occurrence_quality(occurrences)

    assert first == second

    assert len(first.issues) == 2

    assert first.model_dump_json() == (
        second.model_dump_json()
    )

    assert tuple(
        item.model_dump_json()
        for item in occurrences
    ) == before
