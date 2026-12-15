"""Numerical and aggregate performance model verification."""

import math
import runpy

from pathlib import Path

import pytest

from pydantic import ValidationError

from core.models.mining import (
    ActivityPerformance,
    CaseSpanResult,
    InterEventGapsResult,
    OccurrencePerformanceResult,
    TransitionPerformance,
    duration_statistics_from_microseconds,
)


HERE = Path(__file__).parent

SHARED = runpy.run_path(
    str(HERE / "test_mining_models.py")
)

TEMPORAL = runpy.run_path(
    str(HERE / "test_temporal_mining_models.py")
)


def provenance(algorithm, view="canonical_event"):

    payload = SHARED["provenance_payload"]()

    payload["algorithm_id"] = algorithm

    payload["view"] = view

    return payload


def support(unit, eligible, denominator, cases,
            status="available"):

    return SHARED["support_payload"](
        unit=unit,
        eligible=eligible,
        denominator=denominator,
        cases=cases,
        status=status,
        limitations=(
            ()
            if status == "available"
            else ("Restricted synthetic evidence.",)
        ),
    )


def stats(values):

    result = duration_statistics_from_microseconds(values)

    return (
        None
        if result is None
        else result.model_dump(mode="python")
    )


def transition_payload():

    return {
        "source_activity": "A",
        "target_activity": "B",
        "support": support(
            "adjacent_pair", 1, 1, 1
        ),
        "statistics": stats([900_000_000]),
        "evidence": [
            TEMPORAL["gap_payload"](),
        ],
    }


def gaps_payload():

    return {
        "provenance": provenance("inter-event-gaps"),
        "support": support(
            "adjacent_pair", 1, 1, 1
        ),
        "event_count": 3,
        "case_count": 2,
        "transitions": [transition_payload()],
    }


def activity_payload():

    return {
        "activity": "Welding",
        "metric": "queue_waiting_time",
        "candidate_occurrence_count": 1,
        "support": support(
            "occurrence", 1, 1, 1
        ),
        "statistics": stats([600_000_000]),
        "evidence": [{
            "metric": "queue_waiting_time",
            "occurrence": TEMPORAL["occurrence_payload"](),
        }],
    }


def unavailable_activity_payload():

    return {
        "activity": "Inspection",
        "metric": "queue_waiting_time",
        "candidate_occurrence_count": 1,
        "support": support(
            "occurrence", 0, 1, 0, "unavailable"
        ),
        "statistics": None,
        "evidence": [],
    }


def occurrence_result_payload():

    return {
        "provenance": provenance(
            "queue-waiting-time",
            "resolved_occurrence",
        ),
        "metric": "queue_waiting_time",
        "support": support(
            "occurrence", 1, 2, 1, "partial"
        ),
        "event_count": 4,
        "case_count": 1,
        "candidate_occurrence_count": 2,
        "activities": [
            activity_payload(),
            unavailable_activity_payload(),
        ],
    }


def spans_payload():

    return {
        "provenance": provenance("observed-case-span"),
        "support": support("case", 2, 2, 2),
        "event_count": 4,
        "case_count": 2,
        "statistics": stats([0, 1_500_000_000]),
        "spans": [
            TEMPORAL["span_payload"](),
            {
                "case_id": "0008",
                "event_count": 1,
                "first_event_index": 3,
                "last_event_index": 3,
                "first_timestamp": TEMPORAL["START"],
                "last_timestamp": TEMPORAL["START"],
            },
        ],
    }


# =========================================================
# SHARED NUMERICAL ALGORITHM
# =========================================================


@pytest.mark.parametrize(
    ("samples", "expected"),
    [
        (
            [0, 0, 9_000_000],
            (3, 9, 3, 0, 0, 9, math.sqrt(27), 1, 2),
        ),
        (
            [1_000_000, 3_000_000],
            (2, 4, 2, 2, 1, 3, math.sqrt(2), 2, 0),
        ),
        (
            [2_000_000] * 3,
            (3, 6, 2, 2, 2, 2, 0, 3, 0),
        ),
        (
            [0, 0, 0],
            (3, 0, 0, 0, 0, 0, 0, 0, 3),
        ),
    ],
)
def test_independent_statistical_oracles(samples, expected):

    result = duration_statistics_from_microseconds(samples)

    actual = (
        result.count,
        result.sum_seconds,
        result.mean_seconds,
        result.median_seconds,
        result.min_seconds,
        result.max_seconds,
        result.sample_std_seconds,
        result.positive_count,
        result.zero_count,
    )

    assert actual == pytest.approx(expected)


def test_empty_distribution_has_no_statistics():

    assert duration_statistics_from_microseconds([]) is None


@pytest.mark.parametrize("value", [0, 3, 900_000_000])
def test_singleton_distribution(value):

    result = duration_statistics_from_microseconds([value])

    assert result.count == 1

    assert result.sum_seconds == value / 1_000_000

    assert result.sample_std_seconds is None


def test_extreme_durations_preserve_small_variance():

    first = 300_000_000_000_000_000

    result = duration_statistics_from_microseconds([
        first,
        first + 2,
    ])

    assert result.sample_std_seconds == pytest.approx(
        math.sqrt(2) / 1_000_000,
        rel=1e-12,
        abs=0,
    )


def test_statistics_are_independent_of_sample_order():

    samples = [0, 11, 3, 9, 3]

    assert (
        duration_statistics_from_microseconds(samples)
        == duration_statistics_from_microseconds(
            reversed(samples)
        )
    )


@pytest.mark.parametrize(
    "value",
    [
        -1,
        True,
        1.0,
        "1",
        3_652_059 * 86_400_000_000,
    ],
)
def test_invalid_elementary_durations(value):

    with pytest.raises(
        ValueError,
        match="Invalid canonical duration",
    ):

        duration_statistics_from_microseconds([value])


# =========================================================
# TRANSITION PERFORMANCE
# =========================================================


def test_valid_transition_performance():

    result = TransitionPerformance.model_validate(
        transition_payload()
    )

    assert result.transition == ("A", "B")

    assert result.statistics.mean_seconds == 900

    assert result.support.distinct_case_count == 1


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (
            {"target_activity": "C"},
            "Gap does not match transition target",
        ),
        (
            {"evidence": []},
            "requires observed gaps",
        ),
        (
            {"statistics": stats([600_000_000])},
            "Statistics do not match",
        ),
        (
            {"support": support("event", 1, 1, 1)},
            "Incompatible temporal evidence unit",
        ),
        (
            {"support": support("adjacent_pair", 2, 2, 1)},
            "Support does not match eligible evidence",
        ),
        (
            {
                "support": support(
                    "adjacent_pair", 1, 2, 1, "partial"
                ),
            },
            "must cover all observed gaps",
        ),
    ],
)
def test_invalid_transition_performance(change, error):

    payload = transition_payload()

    payload.update(change)

    with pytest.raises(ValidationError, match=error):

        TransitionPerformance.model_validate(payload)


def test_duplicate_gap_evidence_rejected():

    payload = transition_payload()

    payload["evidence"] *= 2

    with pytest.raises(
        ValidationError,
        match="Duplicate adjacent gap",
    ):

        TransitionPerformance.model_validate(payload)


# =========================================================
# INTER-EVENT GAP INVENTORY
# =========================================================


def test_gap_inventory_with_singleton_case():

    result = InterEventGapsResult.model_validate(
        gaps_payload()
    )

    assert result.case_count == 2

    assert result.support.distinct_case_count == 1

    assert result.support.eligible_count == 1


def test_gap_inventory_without_pairs():

    payload = gaps_payload()

    payload.update({
        "event_count": 2,
        "transitions": [],
        "support": support(
            "adjacent_pair", 0, 0, 0, "unavailable"
        ),
    })

    result = InterEventGapsResult.model_validate(payload)

    assert result.transitions == ()

    assert result.support.coverage_ratio is None


def test_gap_inventory_requires_pair_conservation():

    payload = gaps_payload()

    payload["event_count"] = 4

    with pytest.raises(
        ValidationError,
        match="does not conserve adjacent pairs",
    ):

        InterEventGapsResult.model_validate(payload)


def test_duplicate_transition_targets_rejected():

    payload = gaps_payload()

    payload["transitions"] *= 2

    with pytest.raises(
        ValidationError,
        match="Duplicate transition performance target",
    ):

        InterEventGapsResult.model_validate(payload)


def test_partial_target_cannot_be_hidden_by_available_result():

    payload = gaps_payload()

    payload["transitions"][0]["support"] = support(
        "adjacent_pair", 1, 1, 1, "partial"
    )

    with pytest.raises(
        ValidationError,
        match="cannot hide restricted targets",
    ):

        InterEventGapsResult.model_validate(payload)


# =========================================================
# ACTIVITY PERFORMANCE
# =========================================================


def test_valid_activity_performance():

    result = ActivityPerformance.model_validate(
        activity_payload()
    )

    assert result.statistics.mean_seconds == 600

    assert result.support.coverage_ratio == 1.0


def test_unavailable_activity_remains_in_inventory():

    result = ActivityPerformance.model_validate(
        unavailable_activity_payload()
    )

    assert result.statistics is None

    assert result.evidence == ()

    assert result.support.coverage_ratio == 0.0


def test_activity_with_unknown_denominator():

    payload = activity_payload()

    payload["candidate_occurrence_count"] = 2

    payload["support"] = support(
        "occurrence", 1, None, 1, "partial"
    )

    result = ActivityPerformance.model_validate(payload)

    assert result.support.denominator is None

    assert result.statistics.mean_seconds == 600


def test_activity_with_partial_full_coverage():

    payload = activity_payload()

    payload["support"] = support(
        "occurrence", 1, 1, 1, "partial"
    )

    result = ActivityPerformance.model_validate(payload)

    assert result.support.coverage_ratio == 1.0

    assert result.support.evidence_status == "partial"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (
            {"activity": "Cutting"},
            "activity mismatch",
        ),
        (
            {"metric": "processing_duration"},
            "metric mismatch",
        ),
        (
            {"statistics": None},
            "Statistics do not match",
        ),
        (
            {"statistics": stats([0])},
            "Statistics do not match",
        ),
        (
            {
                "support": support(
                    "occurrence", 1, 2, 1, "partial"
                ),
            },
            "Known denominator",
        ),
    ],
)
def test_inconsistent_activity_performance(change, error):

    payload = activity_payload()

    payload.update(change)

    with pytest.raises(ValidationError, match=error):

        ActivityPerformance.model_validate(payload)


def test_duplicate_occurrence_evidence_rejected():

    payload = activity_payload()

    payload["evidence"] *= 2

    with pytest.raises(
        ValidationError,
        match="Source observation reused",
    ):

        ActivityPerformance.model_validate(payload)


def test_unavailable_activity_cannot_contain_zero_statistics():

    payload = unavailable_activity_payload()

    payload["statistics"] = stats([0])

    with pytest.raises(
        ValidationError,
        match="Statistics do not match",
    ):

        ActivityPerformance.model_validate(payload)


# =========================================================
# OCCURRENCE PERFORMANCE INVENTORY
# =========================================================


def test_occurrence_inventory_preserves_unavailable_targets():

    result = OccurrencePerformanceResult.model_validate(
        occurrence_result_payload()
    )

    assert len(result.activities) == 2

    assert result.support.eligible_count == 1

    assert result.support.coverage_ratio == 0.5

    assert result.activities[1].statistics is None


def test_unknown_local_denominator_propagates_globally():

    payload = occurrence_result_payload()

    payload["activities"][1]["support"] = support(
        "occurrence", 0, None, 0, "unavailable"
    )

    payload["support"] = support(
        "occurrence", 1, None, 1, "partial"
    )

    result = OccurrencePerformanceResult.model_validate(
        payload
    )

    assert result.candidate_occurrence_count == 2

    assert result.support.denominator is None

    assert result.support.coverage_ratio is None


def test_unknown_denominator_cannot_be_replaced_by_group_count():

    payload = occurrence_result_payload()

    payload["activities"][1]["support"] = support(
        "occurrence", 0, None, 0, "unavailable"
    )

    with pytest.raises(
        ValidationError,
        match="denominator is inconsistent",
    ):

        OccurrencePerformanceResult.model_validate(payload)


def test_candidate_population_must_be_conserved():

    payload = occurrence_result_payload()

    payload["candidate_occurrence_count"] = 3

    with pytest.raises(
        ValidationError,
        match="does not conserve candidate groups",
    ):

        OccurrencePerformanceResult.model_validate(payload)


def test_occurrence_evidence_must_fit_event_population():

    payload = occurrence_result_payload()

    payload["event_count"] = 3

    with pytest.raises(
        ValidationError,
        match="evidence exceeds the event population",
    ):

        OccurrencePerformanceResult.model_validate(payload)


def test_duplicate_activity_target_rejected():

    payload = occurrence_result_payload()

    payload["activities"][1] = activity_payload()

    with pytest.raises(
        ValidationError,
        match="Duplicate activity performance target",
    ):

        OccurrencePerformanceResult.model_validate(payload)


def test_occurrence_inventory_metric_is_consistent():

    payload = occurrence_result_payload()

    payload["metric"] = "processing_duration"

    with pytest.raises(
        ValidationError,
        match="Activity performance metric mismatch",
    ):

        OccurrencePerformanceResult.model_validate(payload)


def test_distinct_cases_are_not_summed_across_activities():

    payload = occurrence_result_payload()

    second = activity_payload()

    second["activity"] = "Cutting"

    occurrence = second["evidence"][0]["occurrence"]

    occurrence["activity"] = "Cutting"

    occurrence["activity_instance_id"] = "C01"

    occurrence["source_event_indices"] = [3, 4, 5]

    for role, index in (
        ("queue_entry", 3),
        ("start", 4),
        ("completion", 5),
    ):

        occurrence[role]["observations"][0][
            "source_event_index"
        ] = index

    payload.update({
        "event_count": 6,
        "support": support("occurrence", 2, 2, 1),
        "activities": [activity_payload(), second],
    })

    result = OccurrencePerformanceResult.model_validate(
        payload
    )

    assert result.support.distinct_case_count == 1

    assert result.support.eligible_count == 2


# =========================================================
# CASE SPAN INVENTORY
# =========================================================


def test_case_span_inventory_includes_zero_samples():

    result = CaseSpanResult.model_validate(
        spans_payload()
    )

    assert result.statistics.count == 2

    assert result.statistics.mean_seconds == 750

    assert result.statistics.zero_count == 1

    assert result.statistics.positive_fraction == 0.5


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (
            {"event_count": 5},
            "Span inventory does not conserve events",
        ),
        (
            {"case_count": 3},
            "Span inventory does not conserve cases",
        ),
        (
            {"statistics": stats([0, 600_000_000])},
            "Statistics do not match",
        ),
    ],
)
def test_inconsistent_case_span_inventory(change, error):

    payload = spans_payload()

    payload.update(change)

    with pytest.raises(ValidationError, match=error):

        CaseSpanResult.model_validate(payload)


def test_duplicate_case_span_rejected():

    payload = spans_payload()

    payload["spans"][1]["case_id"] = "0007"

    with pytest.raises(
        ValidationError,
        match="Duplicate case span",
    ):

        CaseSpanResult.model_validate(payload)


def test_case_span_boundaries_cannot_be_reused():

    payload = spans_payload()

    payload["spans"][1].update({
        "first_event_index": 0,
        "last_event_index": 0,
    })

    with pytest.raises(
        ValidationError,
        match="Source observation reused across case spans",
    ):

        CaseSpanResult.model_validate(payload)


# =========================================================
# SHARED AGGREGATE CONTRACT
# =========================================================


@pytest.mark.parametrize(
    ("model", "factory", "view"),
    [
        (
            InterEventGapsResult,
            gaps_payload,
            "resolved_occurrence",
        ),
        (
            OccurrencePerformanceResult,
            occurrence_result_payload,
            "canonical_event",
        ),
        (
            CaseSpanResult,
            spans_payload,
            "resolved_occurrence",
        ),
    ],
)
def test_aggregate_requires_correct_view(model, factory, view):

    payload = factory()

    payload["provenance"]["view"] = view

    with pytest.raises(
        ValidationError,
        match="Incompatible temporal analysis view",
    ):

        model.model_validate(payload)


@pytest.mark.parametrize(
    ("model", "factory"),
    [
        (TransitionPerformance, transition_payload),
        (ActivityPerformance, activity_payload),
        (InterEventGapsResult, gaps_payload),
        (OccurrencePerformanceResult, occurrence_result_payload),
        (CaseSpanResult, spans_payload),
    ],
)
def test_performance_model_round_trip(model, factory):

    result = model.model_validate(factory())

    serialized = result.model_dump_json()

    restored = model.model_validate_json(serialized)

    assert restored == result

    assert restored.model_dump_json() == serialized

    assert "NaN" not in serialized

    assert "Infinity" not in serialized

    with pytest.raises(ValidationError):

        result.support = result.support


def test_transition_support_requires_exact_distinct_case_count():

    payload = transition_payload()

    second = TEMPORAL["gap_payload"]()

    second.update({
        "case_id": "0008",
        "source_event_index": 2,
        "target_event_index": 3,
    })

    payload["evidence"].append(second)

    payload["statistics"] = stats([
        900_000_000, 900_000_000
    ])

    payload["support"] = support(
        "adjacent_pair", 2, 2, 1
    )

    with pytest.raises(
        ValidationError,
        match="Support does not match contributing cases",
    ):

        TransitionPerformance.model_validate(payload)


def two_transition_payload():

    payload = gaps_payload()

    second = transition_payload()

    second["source_activity"] = "B"

    second["target_activity"] = "C"

    gap = second["evidence"][0]

    gap.update({
        "source_activity": "B",
        "target_activity": "C",
        "source_event_index": 1,
        "target_event_index": 2,
        "source_timestamp": TEMPORAL["COMPLETE"],
        "target_timestamp": "2026-10-01T09:30:00Z",
    })

    payload.update({
        "event_count": 3,
        "case_count": 1,
        "support": support("adjacent_pair", 2, 2, 1),
        "transitions": [transition_payload(), second],
    })

    return payload


def test_adjacent_gaps_can_share_a_consistent_endpoint():

    result = InterEventGapsResult.model_validate(
        two_transition_payload()
    )

    assert result.support.eligible_count == 2

    assert len(result.transitions) == 2


def test_gap_endpoint_identity_must_be_consistent():

    payload = two_transition_payload()

    second = payload["transitions"][1]

    second["source_activity"] = "X"

    second["evidence"][0]["source_activity"] = "X"

    with pytest.raises(
        ValidationError,
        match="Inconsistent source observation reference",
    ):

        InterEventGapsResult.model_validate(payload)


def test_gap_sequence_cannot_branch():

    payload = two_transition_payload()

    payload["transitions"][1]["evidence"][0][
        "source_event_index"
    ] = 0

    with pytest.raises(
        ValidationError,
        match="sequence contains branching",
    ):

        InterEventGapsResult.model_validate(payload)


def test_disconnected_gaps_in_one_case_are_rejected():

    payload = two_transition_payload()

    payload["transitions"][1]["evidence"][0].update({
        "source_event_index": 3,
        "target_event_index": 4,
    })

    with pytest.raises(
        ValidationError,
        match="one sequence per case",
    ):

        InterEventGapsResult.model_validate(payload)


def test_invalid_aggregate_population():

    payload = occurrence_result_payload()

    payload["candidate_occurrence_count"] = 5

    with pytest.raises(
        ValidationError,
        match="Invalid candidate occurrence population",
    ):

        OccurrencePerformanceResult.model_validate(payload)


def test_source_observations_cannot_contribute_to_two_activities():

    payload = occurrence_result_payload()

    second = activity_payload()

    second["activity"] = "Cutting"

    second["evidence"][0]["occurrence"]["activity"] = (
        "Cutting"
    )

    payload.update({
        "event_count": 6,
        "support": support("occurrence", 2, 2, 1),
        "activities": [activity_payload(), second],
    })

    with pytest.raises(
        ValidationError,
        match="Source observation reused across activities",
    ):

        OccurrencePerformanceResult.model_validate(payload)


def test_activity_cannot_have_more_intervals_than_candidates():

    payload = activity_payload()

    second = TEMPORAL["occurrence_payload"]()

    second["source_event_indices"] = [3, 4, 5]

    second["activity_instance_id"] = "W02"

    for role, index in (
        ("queue_entry", 3),
        ("start", 4),
        ("completion", 5),
    ):

        second[role]["observations"][0][
            "source_event_index"
        ] = index

    payload["evidence"].append({
        "metric": "queue_waiting_time",
        "occurrence": second,
    })

    payload["support"] = support(
        "occurrence", 2, None, 1, "partial"
    )

    payload["statistics"] = stats([
        600_000_000, 600_000_000
    ])

    with pytest.raises(
        ValidationError,
        match="Eligible intervals exceed candidate groups",
    ):

        ActivityPerformance.model_validate(payload)


def test_aggregate_rejects_wrong_evidence_unit():

    payload = gaps_payload()

    payload["support"] = support("event", 1, 1, 1)

    with pytest.raises(
        ValidationError,
        match="Incompatible temporal evidence unit",
    ):

        InterEventGapsResult.model_validate(payload)


def test_aggregate_rejects_excess_case_population():

    payload = gaps_payload()

    payload["case_count"] = 4

    with pytest.raises(
        ValidationError,
        match="Case count exceeds event count",
    ):

        InterEventGapsResult.model_validate(payload)


def test_aggregate_rejects_excess_contributing_cases():

    payload = gaps_payload()

    payload.update({
        "case_count": 1,
        "support": support(
            "adjacent_pair", 2, 2, 2
        ),
    })

    with pytest.raises(
        ValidationError,
        match="Contributing cases exceed total cases",
    ):

        InterEventGapsResult.model_validate(payload)
