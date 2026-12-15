"""Structural mining model tests for WP-M2-05."""

import runpy

from pathlib import Path

import pytest

from pydantic import ValidationError

from core.models.mining import (
    ActivityFrequency,
    FrequencyDFG,
    ObservedRepetition,
    ObservedRepetitionsResult,
    ProcessVariant,
    ProcessVariantsResult,
    TransitionFrequency,
)


SHARED = runpy.run_path(
    str(
        Path(__file__).with_name(
            "test_mining_models.py"
        )
    )
)


def provenance(algorithm):

    payload = SHARED["provenance_payload"]()

    payload["algorithm_id"] = algorithm

    return payload


def support(
    unit,
    population,
    cases,
    status="available",
    limitations=(),
):

    return SHARED["support_payload"](
        unit=unit,
        eligible=population,
        denominator=population,
        cases=cases,
        status=status,
        limitations=limitations,
    )


def activity(name, count):

    return {
        "activity": name,
        "count": count,
    }


def transition(source, target, count):

    return {
        "source_activity": source,
        "target_activity": target,
        "count": count,
    }


def graph_payload():

    return {
        "provenance": provenance("frequency-dfg"),
        "support": support("adjacent_pair", 3, 2),
        "event_count": 6,
        "case_count": 3,
        "activities": [
            activity("A", 3),
            activity("B", 2),
            activity("C", 1),
        ],
        "transitions": [
            transition("A", "B", 2),
            transition("B", "A", 1),
        ],
        "start_activities": [
            activity("A", 2),
            activity("C", 1),
        ],
        "end_activities": [
            activity("A", 1),
            activity("B", 1),
            activity("C", 1),
        ],
    }


def variants_payload():

    return {
        "provenance": provenance("process-variants"),
        "support": support("case", 3, 3),
        "event_count": 6,
        "case_count": 3,
        "variants": [
            {
                "activities": ["A", "B", "A"],
                "case_ids": ["0001"],
            },
            {
                "activities": ["A", "B"],
                "case_ids": ["0002"],
            },
            {
                "activities": ["C"],
                "case_ids": ["0003"],
            },
        ],
    }


def repetitions_payload():

    return {
        "provenance": provenance("observed-repetitions"),
        "support": support(
            "event",
            6,
            3,
            "partial",
            (
                "Repeated labels do not establish rework.",
            ),
        ),
        "event_count": 6,
        "case_count": 3,
        "repetitions": [
            {
                "case_id": "0001",
                "activity": "A",
                "source_event_indices": [0, 2],
            },
        ],
    }


# =========================================================
# ATOMIC FREQUENCY MODELS
# =========================================================


def test_activity_frequency_preserves_label():

    result = ActivityFrequency(
        activity="  A, B  ",
        count=2,
    )

    assert result.activity == "  A, B  "

    assert result.count == 2


@pytest.mark.parametrize(
    "count",
    [0, -1, True, 1.0, "2"],
)
def test_invalid_frequency_counts(count):

    with pytest.raises(ValidationError):

        ActivityFrequency(
            activity="A",
            count=count,
        )

    with pytest.raises(ValidationError):

        TransitionFrequency(
            source_activity="A",
            target_activity="B",
            count=count,
        )


def test_self_loop_is_valid():

    result = TransitionFrequency(
        source_activity="A",
        target_activity="A",
        count=3,
    )

    assert result.transition == ("A", "A")

    assert result.count == 3


# =========================================================
# FREQUENCY DFG
# =========================================================


def test_valid_frequency_graph():

    result = FrequencyDFG.model_validate(
        graph_payload()
    )

    assert result.event_count == 6

    assert result.case_count == 3

    assert result.adjacent_pair_count == 3

    assert result.support.distinct_case_count == 2

    assert len(result.activities) == 3

    assert len(result.transitions) == 2


def test_singleton_only_graph_has_nodes_without_edges():

    payload = {
        "provenance": provenance("frequency-dfg"),
        "support": support(
            "adjacent_pair",
            0,
            0,
            "unavailable",
            ("No adjacent pairs.",),
        ),
        "event_count": 2,
        "case_count": 2,
        "activities": [
            activity("A", 1),
            activity("B", 1),
        ],
        "transitions": [],
        "start_activities": [
            activity("A", 1),
            activity("B", 1),
        ],
        "end_activities": [
            activity("A", 1),
            activity("B", 1),
        ],
    }

    result = FrequencyDFG.model_validate(payload)

    assert len(result.activities) == 2

    assert result.transitions == ()

    assert result.adjacent_pair_count == 0

    assert result.support.evidence_status == "unavailable"

    assert result.support.coverage_ratio is None


def test_graph_with_self_loop():

    result = FrequencyDFG.model_validate({
        "provenance": provenance("frequency-dfg"),
        "support": support("adjacent_pair", 2, 1),
        "event_count": 3,
        "case_count": 1,
        "activities": [activity("A", 3)],
        "transitions": [transition("A", "A", 2)],
        "start_activities": [activity("A", 1)],
        "end_activities": [activity("A", 1)],
    })

    assert result.transitions[0].transition == ("A", "A")


def test_graph_partial_with_full_technical_coverage():

    payload = graph_payload()

    payload["support"] = support(
        "adjacent_pair",
        3,
        2,
        "partial",
        ("Ordering ambiguity.",),
    )

    result = FrequencyDFG.model_validate(payload)

    assert result.support.coverage_ratio == 1.0

    assert result.support.evidence_status == "partial"


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        (
            "case_count",
            7,
            "Case count exceeds event count",
        ),
        (
            "activities",
            [
                activity("A", 3),
                activity("A", 2),
                activity("C", 1),
            ],
            "Duplicate activity frequency",
        ),
        (
            "activities",
            [
                activity("A", 2),
                activity("B", 2),
                activity("C", 1),
            ],
            "Activity frequencies do not conserve",
        ),
        (
            "start_activities",
            [activity("A", 2)],
            "Start frequencies do not conserve",
        ),
        (
            "end_activities",
            [activity("B", 1)],
            "End frequencies do not conserve",
        ),
        (
            "start_activities",
            [activity("X", 3)],
            "Unknown start or end activity",
        ),
        (
            "end_activities",
            [activity("X", 3)],
            "Unknown start or end activity",
        ),
        (
            "transitions",
            [
                transition("A", "B", 1),
                transition("A", "B", 1),
                transition("B", "A", 1),
            ],
            "Duplicate transition frequency",
        ),
        (
            "transitions",
            [
                transition("X", "B", 2),
                transition("B", "A", 1),
            ],
            "unknown activity",
        ),
        (
            "transitions",
            [
                transition("A", "X", 2),
                transition("B", "A", 1),
            ],
            "unknown activity",
        ),
        (
            "transitions",
            [transition("A", "B", 2)],
            "do not conserve adjacent pairs",
        ),
        (
            "start_activities",
            [
                activity("A", 1),
                activity("B", 1),
                activity("C", 1),
            ],
            "Incoming activity frequency is unbalanced",
        ),
        (
            "end_activities",
            [
                activity("A", 2),
                activity("C", 1),
            ],
            "Outgoing activity frequency is unbalanced",
        ),
    ],
)
def test_invalid_graph_invariants(field, value, error):

    payload = graph_payload()

    payload[field] = value

    with pytest.raises(
        ValidationError,
        match=error,
    ):

        FrequencyDFG.model_validate(payload)


def test_graph_rejects_excess_contributing_cases():

    payload = {
        "provenance": provenance("frequency-dfg"),
        "support": support("adjacent_pair", 2, 2),
        "event_count": 3,
        "case_count": 1,
        "activities": [activity("A", 3)],
        "transitions": [transition("A", "A", 2)],
        "start_activities": [activity("A", 1)],
        "end_activities": [activity("A", 1)],
    }

    with pytest.raises(
        ValidationError,
        match="Contributing cases exceed",
    ):

        FrequencyDFG.model_validate(payload)


# =========================================================
# PROCESS VARIANTS
# =========================================================


def test_valid_variants_inventory():

    result = ProcessVariantsResult.model_validate(
        variants_payload()
    )

    assert len(result.variants) == 3

    assert sum(
        item.case_count
        for item in result.variants
    ) == 3

    assert result.event_count == 6


def test_variant_preserves_exact_sequence_and_identifiers():

    variant = ProcessVariant(
        activities=("A, B", "C", "A, B"),
        case_ids=("0001", "0002"),
    )

    assert variant.activities == (
        "A, B", "C", "A, B"
    )

    assert variant.case_ids == ("0001", "0002")

    assert variant.case_count == 2


@pytest.mark.parametrize(
    ("activities", "cases"),
    [
        ([], ["0001"]),
        (["A"], []),
        (["A"], ["0001", "0001"]),
        ([""], ["0001"]),
        (["A"], [" "]),
    ],
)
def test_invalid_variant(activities, cases):

    with pytest.raises(ValidationError):

        ProcessVariant(
            activities=activities,
            case_ids=cases,
        )


def test_duplicate_variant_sequence_rejected():

    payload = variants_payload()

    payload["variants"][1]["activities"] = [
        "A", "B", "A"
    ]

    with pytest.raises(
        ValidationError,
        match="Duplicate process variant sequence",
    ):

        ProcessVariantsResult.model_validate(payload)


def test_case_cannot_belong_to_multiple_variants():

    payload = variants_payload()

    payload["variants"][1]["case_ids"] = ["0001"]

    with pytest.raises(
        ValidationError,
        match="multiple variants",
    ):

        ProcessVariantsResult.model_validate(payload)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        (
            "variants",
            [],
            "Variants do not conserve cases",
        ),
        (
            "event_count",
            7,
            "Variants do not conserve events",
        ),
    ],
)
def test_variant_inventory_conservation(field, value, error):

    payload = variants_payload()

    payload[field] = value

    with pytest.raises(
        ValidationError,
        match=error,
    ):

        ProcessVariantsResult.model_validate(payload)


# =========================================================
# OBSERVED REPETITIONS
# =========================================================


def test_valid_repetition_inventory():

    result = ObservedRepetitionsResult.model_validate(
        repetitions_payload()
    )

    item, = result.repetitions

    assert item.case_id == "0001"

    assert item.observation_count == 2

    assert item.repetition_count == 1

    assert result.total_repetition_count == 1


def test_empty_repetition_inventory_is_valid():

    payload = repetitions_payload()

    payload["repetitions"] = []

    result = ObservedRepetitionsResult.model_validate(
        payload
    )

    assert result.total_repetition_count == 0

    assert result.support.eligible_count == 6

    assert result.support.evidence_status == "partial"


@pytest.mark.parametrize(
    "indices",
    [
        [],
        [0],
        [0, 0],
        [2, 0],
        [-1, 0],
    ],
)
def test_invalid_repetition_references(indices):

    with pytest.raises(ValidationError):

        ObservedRepetition(
            case_id="0001",
            activity="A",
            source_event_indices=indices,
        )


def test_nonconsecutive_source_indices_are_valid():

    result = ObservedRepetition(
        case_id="0001",
        activity="A",
        source_event_indices=(2, 17, 100),
    )

    assert result.observation_count == 3

    assert result.repetition_count == 2


def test_duplicate_repetition_target_rejected():

    payload = repetitions_payload()

    payload["repetitions"].append({
        "case_id": "0001",
        "activity": "A",
        "source_event_indices": [3, 4],
    })

    with pytest.raises(
        ValidationError,
        match="Duplicate repetition target",
    ):

        ObservedRepetitionsResult.model_validate(payload)


def test_repetition_source_reference_cannot_be_reused():

    payload = repetitions_payload()

    payload["repetitions"].append({
        "case_id": "0002",
        "activity": "B",
        "source_event_indices": [2, 3],
    })

    with pytest.raises(
        ValidationError,
        match="Source observation reused",
    ):

        ObservedRepetitionsResult.model_validate(payload)


def test_repetition_case_population_cannot_be_exceeded():

    payload = repetitions_payload()

    payload["repetitions"] = [
        {
            "case_id": f"P{i}",
            "activity": "A",
            "source_event_indices": [
                2 * i,
                2 * i + 1,
            ],
        }
        for i in range(4)
    ]

    with pytest.raises(
        ValidationError,
        match="Repeated-label cases exceed",
    ):

        ObservedRepetitionsResult.model_validate(payload)


def test_repetition_event_population_cannot_be_exceeded():

    payload = repetitions_payload()

    payload["repetitions"][0]["source_event_indices"] = [
        0, 1, 2, 3, 4
    ]

    with pytest.raises(
        ValidationError,
        match="Repetition evidence exceeds",
    ):

        ObservedRepetitionsResult.model_validate(payload)


def test_repetition_analysis_requires_interpretation_limitations():

    payload = repetitions_payload()

    payload["support"] = support("event", 6, 3)

    with pytest.raises(
        ValidationError,
        match="interpretation limitations",
    ):

        ObservedRepetitionsResult.model_validate(payload)


def test_repetition_analysis_requires_all_cases():

    payload = repetitions_payload()

    payload["support"]["distinct_case_count"] = 2

    with pytest.raises(
        ValidationError,
        match="must cover every case",
    ):

        ObservedRepetitionsResult.model_validate(payload)


def test_repetition_case_count_cannot_exceed_event_count():

    payload = repetitions_payload()

    payload["case_count"] = 7

    with pytest.raises(
        ValidationError,
        match="Case count exceeds event count",
    ):

        ObservedRepetitionsResult.model_validate(payload)


# =========================================================
# SHARED STRUCTURAL INVARIANTS
# =========================================================


@pytest.mark.parametrize(
    ("model", "factory"),
    [
        (FrequencyDFG, graph_payload),
        (ProcessVariantsResult, variants_payload),
        (ObservedRepetitionsResult, repetitions_payload),
    ],
)
def test_structural_results_require_canonical_event_view(
    model,
    factory,
):

    payload = factory()

    payload["provenance"]["view"] = (
        "resolved_occurrence"
    )

    with pytest.raises(
        ValidationError,
        match="require the canonical event view",
    ):

        model.model_validate(payload)


def test_incompatible_structural_evidence_unit():

    payload = graph_payload()

    payload["support"]["coverage"]["unit"] = "event"

    with pytest.raises(
        ValidationError,
        match="Incompatible structural evidence unit",
    ):

        FrequencyDFG.model_validate(payload)


def test_structural_result_requires_full_population():

    payload = graph_payload()

    payload["support"] = support(
        "adjacent_pair",
        2,
        1,
    )

    with pytest.raises(
        ValidationError,
        match="must describe the full population",
    ):

        FrequencyDFG.model_validate(payload)


@pytest.mark.parametrize(
    ("model", "factory"),
    [
        (FrequencyDFG, graph_payload),
        (ProcessVariantsResult, variants_payload),
        (ObservedRepetitionsResult, repetitions_payload),
    ],
)
def test_structural_results_are_immutable_and_round_trip(
    model,
    factory,
):

    result = model.model_validate(factory())

    serialized = result.model_dump_json()

    restored = model.model_validate_json(serialized)

    assert restored == result

    assert restored.model_dump_json() == serialized

    with pytest.raises(ValidationError):

        result.event_count = 100
