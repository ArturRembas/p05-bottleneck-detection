"""Temporal mining domain model tests for WP-M2-05."""

import math

from datetime import datetime, timedelta, timezone

import pytest

from pydantic import ValidationError

from core.models.mining import (
    AdjacentGapEvidence,
    CaseSpan,
    DurationStatistics,
    OccurrenceIntervalEvidence,
    elapsed_microseconds,
)


QUEUE = "2026-10-01T08:50:00Z"

START = "2026-10-01T09:00:00Z"

COMPLETE = "2026-10-01T09:15:00Z"


def statistics_payload():

    # Independent oracle: three samples [0, 0, 9].

    return {
        "count": 3,
        "sum_seconds": 9.0,
        "mean_seconds": 3.0,
        "median_seconds": 0.0,
        "min_seconds": 0.0,
        "max_seconds": 9.0,
        "sample_std_seconds": math.sqrt(27),
        "positive_count": 1,
        "zero_count": 2,
    }


def gap_payload():

    return {
        "case_id": "0007",
        "source_activity": "A",
        "target_activity": "B",
        "source_event_index": 0,
        "target_event_index": 1,
        "source_timestamp": START,
        "target_timestamp": COMPLETE,
    }


def endpoint(index, field, timestamp):

    if timestamp is None:

        return {
            "status": "missing",
            "observations": [],
        }

    return {
        "status": "resolved",
        "observations": [
            {
                "source_event_index": index,
                "field": field,
                "timestamp": timestamp,
            },
        ],
    }


def occurrence_payload(
    *,
    queue=QUEUE,
    start=START,
    completion=COMPLETE,
    ambiguities=(),
):

    return {
        "case_id": "0007",
        "activity": "Welding",
        "activity_instance_id": "W01",
        "source_event_indices": [0, 1, 2],
        "queue_entry": endpoint(
            0, "timestamp", queue
        ),
        "start": endpoint(
            1, "timestamp", start
        ),
        "completion": endpoint(
            2, "timestamp", completion
        ),
        "association_ambiguities": ambiguities,
    }


def span_payload():

    return {
        "case_id": "0007",
        "event_count": 3,
        "first_event_index": 0,
        "last_event_index": 2,
        "first_timestamp": QUEUE,
        "last_timestamp": COMPLETE,
    }


# =========================================================
# EXACT ELAPSED ARITHMETIC
# =========================================================


def test_exact_microsecond_arithmetic():

    first = datetime(
        2026, 10, 1,
        tzinfo=timezone.utc,
    )

    assert elapsed_microseconds(
        first,
        first + timedelta(microseconds=3),
    ) == 3


def test_exact_arithmetic_across_full_calendar_range():

    first = datetime(
        1, 1, 1,
        tzinfo=timezone.utc,
    )

    last = datetime(
        9999, 12, 31,
        23, 59, 59, 999999,
        tzinfo=timezone.utc,
    )

    # Independent Gregorian calendar oracle:
    # 3,652,059 days from year 1 to year 10000.

    expected = (
        3_652_059 * 86_400_000_000 - 1
    )

    assert elapsed_microseconds(first, last) == expected


def test_negative_elapsed_duration_rejected():

    first = datetime(
        2026, 10, 1,
        tzinfo=timezone.utc,
    )

    with pytest.raises(
        ValueError,
        match="cannot be negative",
    ):

        elapsed_microseconds(
            first,
            first - timedelta(microseconds=1),
        )


# =========================================================
# DURATION STATISTICS
# =========================================================


def test_dv13_descriptive_statistics():

    result = DurationStatistics.model_validate(
        statistics_payload()
    )

    assert result.count == 3

    assert result.mean_seconds == 3.0

    assert result.median_seconds == 0.0

    assert result.sample_std_seconds == pytest.approx(
        5.196152422706632
    )

    assert result.positive_fraction == pytest.approx(
        1 / 3
    )


@pytest.mark.parametrize(
    "value",
    [0.0, 900.0, 0.000003],
)
def test_singleton_statistics(value):

    result = DurationStatistics(
        count=1,
        sum_seconds=value,
        mean_seconds=value,
        median_seconds=value,
        min_seconds=value,
        max_seconds=value,
        sample_std_seconds=None,
        positive_count=int(value > 0),
        zero_count=int(value == 0),
    )

    assert result.sample_std_seconds is None

    assert result.positive_fraction == int(value > 0)


def test_all_zero_statistics():

    result = DurationStatistics(
        count=3,
        sum_seconds=0,
        mean_seconds=0,
        median_seconds=0,
        min_seconds=0,
        max_seconds=0,
        sample_std_seconds=0,
        positive_count=0,
        zero_count=3,
    )

    assert result.positive_fraction == 0

    assert result.mean_seconds == 0

    assert result.sample_std_seconds == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"count": 0},
        {"positive_count": 2},
        {"zero_count": -1},
        {"median_seconds": 10},
        {"mean_seconds": 10},
        {"sum_seconds": 8},
        {"min_seconds": 1},
        {
            "positive_count": 0,
            "zero_count": 3,
        },
        {"sample_std_seconds": None},
        {"sample_std_seconds": float("nan")},
        {"sum_seconds": float("inf")},
        {"min_seconds": -1},
        {"mean_seconds": True},
        {"median_seconds": "0"},
    ],
)
def test_invalid_statistics_rejected(changes):

    payload = statistics_payload()

    payload.update(changes)

    with pytest.raises(ValidationError):

        DurationStatistics.model_validate(payload)


def test_singleton_cannot_have_sample_deviation():

    with pytest.raises(
        ValidationError,
        match="Singleton sample deviation",
    ):

        DurationStatistics(
            count=1,
            sum_seconds=5,
            mean_seconds=5,
            median_seconds=5,
            min_seconds=5,
            max_seconds=5,
            sample_std_seconds=0,
            positive_count=1,
            zero_count=0,
        )


def test_inconsistent_singleton_statistics():

    with pytest.raises(
        ValidationError,
        match="Singleton statistics",
    ):

        DurationStatistics(
            count=1,
            sum_seconds=5,
            mean_seconds=5,
            median_seconds=4,
            min_seconds=4,
            max_seconds=6,
            sample_std_seconds=None,
            positive_count=1,
            zero_count=0,
        )


def test_all_zero_samples_cannot_have_positive_deviation():

    with pytest.raises(
        ValidationError,
        match="All-zero samples",
    ):

        DurationStatistics(
            count=3,
            sum_seconds=0,
            mean_seconds=0,
            median_seconds=0,
            min_seconds=0,
            max_seconds=0,
            sample_std_seconds=1,
            positive_count=0,
            zero_count=3,
        )


# =========================================================
# ADJACENT GAP EVIDENCE
# =========================================================


def test_observed_gap():

    result = AdjacentGapEvidence.model_validate(
        gap_payload()
    )

    assert result.case_id == "0007"

    assert result.transition == ("A", "B")

    assert result.duration_microseconds == 900_000_000

    assert result.duration_seconds == 900.0


def test_microsecond_gap():

    payload = gap_payload()

    payload.update({
        "source_timestamp": "2026-10-01T09:00:00.000001Z",
        "target_timestamp": "2026-10-01T09:00:00.000004Z",
    })

    result = AdjacentGapEvidence.model_validate(payload)

    assert result.duration_microseconds == 3

    assert result.duration_seconds == 0.000003


def test_zero_gap_with_canonical_tie_break():

    payload = gap_payload()

    payload["target_timestamp"] = START

    result = AdjacentGapEvidence.model_validate(payload)

    assert result.duration_microseconds == 0


def test_source_index_may_decrease_when_time_increases():

    payload = gap_payload()

    payload["source_event_index"] = 17

    result = AdjacentGapEvidence.model_validate(payload)

    assert result.duration_seconds == 900


@pytest.mark.parametrize(
    "changes",
    [
        {"target_event_index": 0},
        {"target_timestamp": QUEUE},
        {
            "target_timestamp": START,
            "source_event_index": 2,
        },
        {"source_timestamp": "2026-10-01T09:00:00"},
    ],
)
def test_invalid_gap_rejected(changes):

    payload = gap_payload()

    payload.update(changes)

    with pytest.raises(ValidationError):

        AdjacentGapEvidence.model_validate(payload)


# =========================================================
# OCCURRENCE INTERVAL EVIDENCE
# =========================================================


@pytest.mark.parametrize(
    ("metric", "expected_seconds"),
    [
        ("processing_duration", 900),
        ("queue_waiting_time", 600),
    ],
)
def test_occurrence_interval(metric, expected_seconds):

    result = OccurrenceIntervalEvidence.model_validate({
        "metric": metric,
        "occurrence": occurrence_payload(),
    })

    assert result.occurrence.case_id == "0007"

    assert result.occurrence.activity == "Welding"

    assert result.duration_seconds == expected_seconds

    assert (
        result.duration_microseconds
        == expected_seconds * 1_000_000
    )


@pytest.mark.parametrize(
    "metric",
    [
        "processing_duration",
        "queue_waiting_time",
    ],
)
def test_zero_occurrence_interval(metric):

    result = OccurrenceIntervalEvidence.model_validate({
        "metric": metric,
        "occurrence": occurrence_payload(
            queue=START,
            completion=START,
        ),
    })

    assert result.duration_microseconds == 0


@pytest.mark.parametrize(
    ("metric", "changes"),
    [
        ("processing_duration", {"start": None}),
        ("processing_duration", {"completion": QUEUE}),
        ("queue_waiting_time", {"queue": None}),
        ("queue_waiting_time", {"queue": COMPLETE}),
        (
            "processing_duration",
            {"ambiguities": ("UNCERTAIN_ASSOCIATION",)},
        ),
        (
            "queue_waiting_time",
            {"ambiguities": ("UNCERTAIN_ASSOCIATION",)},
        ),
        ("inter_event_gaps", {}),
    ],
)
def test_ineligible_occurrence_interval_rejected(
    metric,
    changes,
):

    with pytest.raises(ValidationError):

        OccurrenceIntervalEvidence.model_validate({
            "metric": metric,
            "occurrence": occurrence_payload(**changes),
        })


def test_processing_conflict_does_not_invalidate_waiting():

    result = OccurrenceIntervalEvidence.model_validate({
        "metric": "queue_waiting_time",
        "occurrence": occurrence_payload(
            completion=QUEUE,
        ),
    })

    assert result.occurrence.processing_status == (
        "contradictory"
    )

    assert result.duration_seconds == 600


def test_waiting_conflict_does_not_invalidate_processing():

    result = OccurrenceIntervalEvidence.model_validate({
        "metric": "processing_duration",
        "occurrence": occurrence_payload(
            queue=COMPLETE,
        ),
    })

    assert result.occurrence.waiting_status == (
        "contradictory"
    )

    assert result.duration_seconds == 900


def test_waiting_does_not_require_completion():

    result = OccurrenceIntervalEvidence.model_validate({
        "metric": "queue_waiting_time",
        "occurrence": occurrence_payload(
            completion=None,
        ),
    })

    assert result.duration_seconds == 600


# =========================================================
# OBSERVED CASE SPANS
# =========================================================


def test_observed_case_span():

    result = CaseSpan.model_validate(
        span_payload()
    )

    assert result.event_count == 3

    assert result.duration_seconds == 1500


def test_singleton_case_span():

    payload = span_payload()

    payload.update({
        "event_count": 1,
        "last_event_index": 0,
        "last_timestamp": QUEUE,
    })

    result = CaseSpan.model_validate(payload)

    assert result.duration_microseconds == 0


def test_multiple_observations_can_have_zero_span():

    payload = span_payload()

    payload["last_timestamp"] = QUEUE

    result = CaseSpan.model_validate(payload)

    assert result.event_count == 3

    assert result.duration_seconds == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"event_count": 0},
        {"event_count": 1},
        {
            "event_count": 1,
            "last_event_index": 0,
        },
        {
            "event_count": 1,
            "last_timestamp": QUEUE,
        },
        {"last_event_index": 0},
        {"first_timestamp": "2026-10-01T10:00:00Z"},
        {
            "last_timestamp": QUEUE,
            "first_event_index": 3,
        },
    ],
)
def test_invalid_case_span_rejected(changes):

    payload = span_payload()

    payload.update(changes)

    with pytest.raises(ValidationError):

        CaseSpan.model_validate(payload)


# =========================================================
# SERIALIZATION AND IMMUTABILITY
# =========================================================


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (DurationStatistics, statistics_payload()),
        (AdjacentGapEvidence, gap_payload()),
        (
            OccurrenceIntervalEvidence,
            {
                "metric": "processing_duration",
                "occurrence": occurrence_payload(),
            },
        ),
        (CaseSpan, span_payload()),
    ],
)
def test_temporal_model_round_trip(model, payload):

    result = model.model_validate(payload)

    serialized = result.model_dump_json()

    restored = model.model_validate_json(serialized)

    assert restored == result

    assert restored.model_dump_json() == serialized

    assert "NaN" not in serialized

    assert "Infinity" not in serialized

    field = next(iter(payload))

    with pytest.raises(ValidationError):

        setattr(
            result,
            field,
            getattr(result, field),
        )


def test_minimum_must_agree_with_zero_count():

    payload = statistics_payload()

    payload.update({
        "min_seconds": 1.0,
        "median_seconds": 1.0,
    })

    with pytest.raises(
        ValidationError,
        match="Minimum is inconsistent with zero count",
    ):

        DurationStatistics.model_validate(payload)


def test_sum_must_agree_with_positive_count():

    payload = statistics_payload()

    payload.update({
        "sum_seconds": 0.0,
        "mean_seconds": 0.0,
    })

    with pytest.raises(
        ValidationError,
        match="Sum is inconsistent with positive count",
    ):

        DurationStatistics.model_validate(payload)
