"""Tests for shared potential duplicate detection."""

from dataclasses import FrozenInstanceError

import pytest

from core.ingestion.duplicate_detection import (
    detect_potential_duplicates,
)

from core.models.event_log import CanonicalEvent


def event(index, **overrides):

    payload = {
        "case_id": "P001",
        "activity": "Welding",
        "timestamp": "2026-10-01T09:15:00Z",
        "source_event_index": index,
    }

    payload.update(overrides)

    return CanonicalEvent.model_validate(payload)


def assert_duplicates(events, affected, warnings):

    result = detect_potential_duplicates(events)

    assert result.affected_indices == affected

    assert result.warning_indices == warnings


def test_empty_population():

    assert_duplicates(
        [],
        (),
        (),
    )


def test_single_observation():

    assert_duplicates(
        [event(0)],
        (),
        (),
    )


def test_unidentified_equivalent_observations():

    assert_duplicates(
        [
            event(0),
            event(1),
            event(2),
        ],
        (0, 1, 2),
        (1, 2),
    )


def test_distinct_declared_event_ids():

    assert_duplicates(
        [
            event(0, event_id="E001"),
            event(1, event_id="E002"),
        ],
        (),
        (),
    )


@pytest.mark.parametrize(
    "identified_first",
    [True, False],
)
def test_mixed_event_identity(identified_first):

    identified_index = (
        0 if identified_first else 1
    )

    anonymous_index = (
        1 if identified_first else 0
    )

    events = [
        event(
            identified_index,
            event_id="E001",
        ),
        event(anonymous_index),
    ]

    assert_duplicates(
        events,
        (0, 1),
        (anonymous_index,),
    )


def test_multiple_identified_members_with_anonymous_member():

    assert_duplicates(
        [
            event(0, event_id="E001"),
            event(1),
            event(2, event_id="E002"),
            event(3),
        ],
        (0, 1, 2, 3),
        (1, 3),
    )


def test_independent_equivalence_groups():

    assert_duplicates(
        [
            event(0),
            event(1, case_id="P002"),
            event(2),
            event(
                3,
                case_id="P002",
                event_id="E001",
            ),
            event(4, case_id="P003"),
        ],
        (0, 1, 2, 3),
        (1, 2),
    )


@pytest.mark.parametrize(
    ("field", "different_value"),
    [
        ("case_id", "P002"),
        ("activity", "Inspection"),
        (
            "timestamp",
            "2026-10-01T09:16:00Z",
        ),
        ("activity_instance_id", "W01"),
        ("resource_id", "M01"),
        ("lifecycle", "complete"),
        (
            "start_timestamp",
            "2026-10-01T09:00:00Z",
        ),
        (
            "queue_entry",
            "2026-10-01T08:50:00Z",
        ),
    ],
)
def test_different_attributes_do_not_match(
    field,
    different_value,
):

    assert_duplicates(
        [
            event(0),
            event(
                1,
                **{field: different_value},
            ),
        ],
        (),
        (),
    )


def test_deterministic_order_and_immutability():

    events = [
        event(7),
        event(2, event_id="E001"),
        event(4),
    ]

    before = tuple(
        item.model_dump_json()
        for item in events
    )

    first = detect_potential_duplicates(events)

    second = detect_potential_duplicates(
        reversed(events)
    )

    assert first == second

    assert first.affected_indices == (2, 4, 7)

    assert first.warning_indices == (4, 7)

    assert tuple(
        item.model_dump_json()
        for item in events
    ) == before

    with pytest.raises(FrozenInstanceError):

        first.affected_indices = ()
