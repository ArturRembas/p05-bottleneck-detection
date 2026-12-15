"""Domain invariant tests for activity occurrence evidence."""

import pytest

from pydantic import ValidationError

from core.models.occurrence import (
    EndpointEvidence,
    EndpointField,
    EndpointObservation,
    EndpointStatus,
    IntervalEvidenceStatus,
    OccurrenceEvidence,
)


QUEUE = "2026-10-01T08:00:00Z"

START = "2026-10-01T08:10:00Z"

COMPLETE = "2026-10-01T08:25:00Z"

LATE_QUEUE = "2026-10-01T08:15:00Z"

EARLY_COMPLETE = "2026-10-01T08:05:00Z"


def observation(index, field, timestamp):

    return EndpointObservation(
        source_event_index=index,
        field=field,
        timestamp=timestamp,
    )


def resolved(*observations):

    return EndpointEvidence(
        status=EndpointStatus.RESOLVED,
        observations=observations,
    )


def missing():

    return EndpointEvidence(
        status=EndpointStatus.MISSING,
    )


def ambiguous(*observations):

    return EndpointEvidence(
        status=EndpointStatus.AMBIGUOUS,
        observations=observations,
    )


def occurrence_payload():

    return {
        "case_id": "0007",
        "activity": "Welding",
        "activity_instance_id": "W01",
        "source_event_indices": (0, 1, 2),
        "queue_entry": resolved(
            observation(0, "timestamp", QUEUE)
        ),
        "start": resolved(
            observation(1, "timestamp", START)
        ),
        "completion": resolved(
            observation(2, "timestamp", COMPLETE)
        ),
    }


def make_occurrence(**overrides):

    data = occurrence_payload()

    data.update(overrides)

    return OccurrenceEvidence.model_validate(data)


# ---------------------------------------------------------
# Endpoint observations
# ---------------------------------------------------------


def test_endpoint_reference():

    item = observation(7, "queue_entry", QUEUE)

    assert item.reference == (
        7,
        EndpointField.QUEUE_ENTRY,
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_event_index", -1),
        ("source_event_index", True),
        ("source_event_index", 1.0),
        ("field", "inferred_timestamp"),
        ("timestamp", "2026-10-01T08:00:00"),
        ("timestamp", "2026-10-01T08:00:00+02:00"),
        ("timestamp", "2026-10-01T24:00:00Z"),
    ],
)
def test_invalid_endpoint_observation(field, value):

    data = {
        "source_event_index": 0,
        "field": "timestamp",
        "timestamp": QUEUE,
    }

    data[field] = value

    with pytest.raises(ValidationError):

        EndpointObservation.model_validate(data)


# ---------------------------------------------------------
# Endpoint evidence
# ---------------------------------------------------------


def test_missing_endpoint():

    evidence = missing()

    assert evidence.instant is None

    assert evidence.observations == ()


def test_resolved_endpoint():

    item = observation(0, "timestamp", START)

    evidence = resolved(item)

    assert evidence.instant == item.timestamp


def test_concordant_endpoint_observations():

    first = observation(0, "timestamp", START)

    second = observation(1, "start_timestamp", START)

    evidence = resolved(first, second)

    assert evidence.instant == first.timestamp

    assert evidence.observations == (first, second)


def test_conflicting_endpoint_observations():

    first = observation(0, "timestamp", START)

    second = observation(1, "start_timestamp", QUEUE)

    evidence = ambiguous(first, second)

    assert evidence.instant is None

    assert len(evidence.observations) == 2


def test_equal_competing_transitions_can_remain_ambiguous():

    first = observation(0, "timestamp", START)

    second = observation(1, "timestamp", START)

    evidence = ambiguous(first, second)

    assert evidence.instant is None


@pytest.mark.parametrize(
    ("status", "items"),
    [
        ("resolved", ()),
        (
            "resolved",
            (
                observation(0, "timestamp", START),
                observation(1, "timestamp", QUEUE),
            ),
        ),
        (
            "missing",
            (observation(0, "timestamp", START),),
        ),
        ("ambiguous", ()),
        (
            "ambiguous",
            (observation(0, "timestamp", START),),
        ),
        (
            "resolved",
            (
                observation(0, "timestamp", START),
                observation(0, "timestamp", START),
            ),
        ),
    ],
)
def test_invalid_endpoint_evidence(status, items):

    with pytest.raises(ValidationError):

        EndpointEvidence(
            status=status,
            observations=items,
        )


# ---------------------------------------------------------
# Independent interval eligibility
# ---------------------------------------------------------


def endpoint_at(index, timestamp):

    if timestamp is None:

        return missing()

    return resolved(
        observation(index, "timestamp", timestamp)
    )


@pytest.mark.parametrize(
    (
        "queue",
        "start",
        "complete",
        "expected_waiting",
        "expected_processing",
    ),
    [
        (
            QUEUE, START, COMPLETE,
            "eligible", "eligible",
        ),
        (
            None, START, COMPLETE,
            "missing", "eligible",
        ),
        (
            LATE_QUEUE, START, COMPLETE,
            "contradictory", "eligible",
        ),
        (
            QUEUE, START, EARLY_COMPLETE,
            "eligible", "contradictory",
        ),
        (
            START, START, COMPLETE,
            "eligible", "eligible",
        ),
        (
            QUEUE, START, START,
            "eligible", "eligible",
        ),
        (
            QUEUE, START, None,
            "eligible", "missing",
        ),
        (
            QUEUE, None, COMPLETE,
            "missing", "missing",
        ),
        (
            None, None, None,
            "missing", "missing",
        ),
        (
            LATE_QUEUE, START, EARLY_COMPLETE,
            "contradictory", "contradictory",
        ),
    ],
)
def test_independent_interval_statuses(
    queue,
    start,
    complete,
    expected_waiting,
    expected_processing,
):

    result = make_occurrence(
        queue_entry=endpoint_at(0, queue),
        start=endpoint_at(1, start),
        completion=endpoint_at(2, complete),
    )

    assert result.waiting_status == expected_waiting

    assert result.processing_status == expected_processing


def test_ambiguous_start_affects_both_intervals():

    result = make_occurrence(
        start=ambiguous(
            observation(1, "timestamp", START),
            observation(1, "start_timestamp", QUEUE),
        ),
    )

    assert result.waiting_status == (
        IntervalEvidenceStatus.AMBIGUOUS
    )

    assert result.processing_status == (
        IntervalEvidenceStatus.AMBIGUOUS
    )


def test_ambiguous_queue_affects_waiting_only():

    result = make_occurrence(
        queue_entry=ambiguous(
            observation(0, "timestamp", QUEUE),
            observation(0, "queue_entry", LATE_QUEUE),
        ),
    )

    assert result.waiting_status == "ambiguous"

    assert result.processing_status == "eligible"


def test_ambiguous_completion_affects_processing_only():

    result = make_occurrence(
        source_event_indices=(0, 1, 2, 3),
        completion=ambiguous(
            observation(2, "timestamp", COMPLETE),
            observation(3, "timestamp", COMPLETE),
        ),
    )

    assert result.waiting_status == "eligible"

    assert result.processing_status == "ambiguous"


def test_ambiguous_association_blocks_both_intervals():

    result = make_occurrence(
        association_ambiguities=(
            "Occurrence identity is not unambiguous.",
        ),
    )

    assert result.waiting_status == "ambiguous"

    assert result.processing_status == "ambiguous"


# ---------------------------------------------------------
# Occurrence provenance and invariants
# ---------------------------------------------------------


def test_inline_occurrence_evidence():

    result = make_occurrence(
        source_event_indices=(7,),
        activity_instance_id=None,
        queue_entry=resolved(
            observation(7, "queue_entry", QUEUE)
        ),
        start=resolved(
            observation(7, "start_timestamp", START)
        ),
        completion=resolved(
            observation(7, "timestamp", COMPLETE)
        ),
    )

    assert result.source_event_indices == (7,)

    assert result.waiting_status == "eligible"

    assert result.processing_status == "eligible"


def test_occurrence_preserves_identity():

    result = make_occurrence()

    assert result.case_id == "0007"

    assert result.activity == "Welding"

    assert result.activity_instance_id == "W01"


@pytest.mark.parametrize(
    "indices",
    [
        (),
        (0, 0, 1, 2),
        (2, 1, 0),
        (-1, 0, 1, 2),
        (True, 1, 2),
    ],
)
def test_invalid_source_indices(indices):

    with pytest.raises(ValidationError):

        make_occurrence(
            source_event_indices=indices
        )


def test_endpoint_outside_occurrence_is_rejected():

    with pytest.raises(ValidationError):

        make_occurrence(
            completion=resolved(
                observation(99, "timestamp", COMPLETE)
            ),
        )


@pytest.mark.parametrize(
    ("endpoint", "field"),
    [
        ("queue_entry", "start_timestamp"),
        ("start", "queue_entry"),
        ("completion", "start_timestamp"),
    ],
)
def test_incompatible_endpoint_field(endpoint, field):

    with pytest.raises(ValidationError):

        make_occurrence(**{
            endpoint: resolved(
                observation(0, field, QUEUE)
            ),
        })


def test_same_value_cannot_support_multiple_roles():

    with pytest.raises(ValidationError):

        make_occurrence(
            start=resolved(
                observation(0, "timestamp", QUEUE)
            ),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("case_id", ""),
        ("activity", " "),
        ("activity_instance_id", ""),
        ("association_ambiguities", ("",)),
    ],
)
def test_invalid_occurrence_fields(field, value):

    with pytest.raises(ValidationError):

        make_occurrence(**{field: value})


def test_occurrence_round_trip():

    result = make_occurrence()

    restored = OccurrenceEvidence.model_validate_json(
        result.model_dump_json()
    )

    assert restored == result

    assert restored.model_dump_json() == (
        result.model_dump_json()
    )

    assert restored.waiting_status == "eligible"

    assert restored.processing_status == "eligible"


@pytest.mark.parametrize(
    "component",
    ["occurrence", "evidence", "observation"],
)
def test_occurrence_models_are_immutable(component):

    result = make_occurrence()

    targets = {
        "occurrence": (
            result,
            "case_id",
            "changed",
        ),
        "evidence": (
            result.start,
            "status",
            EndpointStatus.MISSING,
        ),
        "observation": (
            result.start.observations[0],
            "source_event_index",
            99,
        ),
    }

    target, field, value = targets[component]

    with pytest.raises(ValidationError):

        setattr(target, field, value)


def test_derived_interval_statuses_are_not_serialized():

    result = make_occurrence()

    payload = result.model_dump()

    assert "waiting_status" not in payload

    assert "processing_status" not in payload

    assert "instant" not in payload["start"]
