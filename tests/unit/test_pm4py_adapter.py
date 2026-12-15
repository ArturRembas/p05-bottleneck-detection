"""PM4Py adapter verification and fault injection."""

import runpy

from dataclasses import FrozenInstanceError
from pathlib import Path

import numpy as np
import pytest

from core.mining import pm4py_adapter as adapter


HERE = Path(__file__).parent

ROOT = HERE.parents[1]

PROJECTION = runpy.run_path(
    str(HERE / "test_mining_projection.py")
)

T0 = "2026-10-01T08:00:00Z"

T1 = "2026-10-01T09:00:00Z"

T2 = "2026-10-01T10:00:00Z"


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests"
            / "integration"
            / "test_ingestion_acceptance.py"
        )
    )


def make_log(helpers, rows):

    return PROJECTION["canonical_log"](
        helpers,
        rows,
    )


@pytest.fixture
def reference_log(helpers):

    return make_log(
        helpers,
        [
            ("0001", "A", T0),
            ("0001", "B", T1),
            ("0001", "A", T2),
            ("0002", "A", T0),
            ("0002", "B", T1),
            ("0003", "C", T0),
        ],
    )


def activity_counts(entries):

    return {
        item.activity: item.count
        for item in entries
    }


def transition_counts(result):

    return {
        item.transition: item.count
        for item in result.transitions
    }


def variants_by_sequence(result):

    return {
        item.activities: item.case_ids
        for item in result.variants
    }


# =========================================================
# REAL PM4PY DISCOVERY
# =========================================================


def test_frequency_dfg_independent_oracle(reference_log):

    result = adapter.discover_frequency_dfg(
        reference_log
    )

    assert result.event_count == 6

    assert result.case_count == 3

    assert result.pair_case_count == 2

    assert activity_counts(result.activities) == {
        "A": 3,
        "B": 2,
        "C": 1,
    }

    assert transition_counts(result) == {
        ("A", "B"): 2,
        ("B", "A"): 1,
    }

    assert activity_counts(result.start_activities) == {
        "A": 2,
        "C": 1,
    }

    assert activity_counts(result.end_activities) == {
        "A": 1,
        "B": 1,
        "C": 1,
    }


def test_variants_independent_oracle(reference_log):

    result = adapter.discover_process_variants(
        reference_log
    )

    assert result.event_count == 6

    assert result.case_count == 3

    assert variants_by_sequence(result) == {
        ("A", "B", "A"): ("0001",),
        ("A", "B"): ("0002",),
        ("C",): ("0003",),
    }


def test_identical_variants_group_multiple_cases(helpers):

    log = make_log(
        helpers,
        [
            ("0007", "A", T0),
            ("0007", "B", T1),
            ("7", "A", T0),
            ("7", "B", T1),
        ],
    )

    result = adapter.discover_process_variants(log)

    variant, = result.variants

    assert variant.activities == ("A", "B")

    assert variant.case_ids == ("0007", "7")

    assert variant.case_count == 2


def test_singleton_only_log(helpers):

    log = make_log(
        helpers,
        [
            ("0001", "A", T0),
            ("0002", "B", T1),
            ("0003", "A", T2),
        ],
    )

    graph = adapter.discover_frequency_dfg(log)

    variants = adapter.discover_process_variants(log)

    assert graph.transitions == ()

    assert graph.pair_case_count == 0

    assert activity_counts(graph.activities) == {
        "A": 2,
        "B": 1,
    }

    assert graph.start_activities == graph.activities

    assert graph.end_activities == graph.activities

    assert variants_by_sequence(variants) == {
        ("A",): ("0001", "0003"),
        ("B",): ("0002",),
    }


def test_equal_timestamps_preserve_canonical_order(helpers):

    log = make_log(
        helpers,
        [
            ("0002", "Z", T0),
            ("0001", "B", T1),
            ("0002", "A", T0),
            ("0001", "A", T0),
            ("0002", "M", T1),
        ],
    )

    graph = adapter.discover_frequency_dfg(log)

    variants = adapter.discover_process_variants(log)

    assert transition_counts(graph) == {
        ("A", "B"): 1,
        ("Z", "A"): 1,
        ("A", "M"): 1,
    }

    assert variants_by_sequence(variants) == {
        ("A", "B"): ("0001",),
        ("Z", "A", "M"): ("0002",),
    }


def test_potential_duplicates_and_self_loops_preserved(helpers):

    log = make_log(
        helpers,
        [
            ("0001", "A", T0),
            ("0001", "A", T0),
            ("0001", "A", T1),
        ],
    )

    graph = adapter.discover_frequency_dfg(log)

    variants = adapter.discover_process_variants(log)

    assert graph.event_count == 3

    assert transition_counts(graph) == {
        ("A", "A"): 2,
    }

    assert variants_by_sequence(variants) == {
        ("A", "A", "A"): ("0001",),
    }


def test_variant_labels_with_delimiters_do_not_collide(
    helpers,
):

    log = make_log(
        helpers,
        [
            ("0001", "A,B", T0),
            ("0002", "A", T0),
            ("0002", "B", T1),
            ("0003", "Saldatura \u03b1", T0),
            ("0003", "A -> B", T1),
        ],
    )

    graph = adapter.discover_frequency_dfg(log)

    variants = adapter.discover_process_variants(log)

    assert transition_counts(graph) == {
        ("A", "B"): 1,
        ("Saldatura \u03b1", "A -> B"): 1,
    }

    assert variants_by_sequence(variants) == {
        ("A,B",): ("0001",),
        ("A", "B"): ("0002",),
        ("Saldatura \u03b1", "A -> B"): ("0003",),
    }


def test_microsecond_order_is_preserved(helpers):

    log = make_log(
        helpers,
        [
            (
                "0001",
                "B",
                "2026-10-01T08:00:00.000004Z",
            ),
            (
                "0001",
                "A",
                "2026-10-01T08:00:00.000001Z",
            ),
        ],
    )

    graph = adapter.discover_frequency_dfg(log)

    variants = adapter.discover_process_variants(log)

    assert transition_counts(graph) == {
        ("A", "B"): 1,
    }

    assert variants_by_sequence(variants) == {
        ("A", "B"): ("0001",),
    }


@pytest.mark.parametrize(
    "year",
    [1, 1600, 2026, 2500, 9999],
)
def test_discovery_across_supported_timestamp_domain(
    helpers,
    year,
):

    log = make_log(
        helpers,
        [
            (
                "0001",
                "A",
                f"{year:04d}-01-01T08:00:00.000001Z",
            ),
            (
                "0001",
                "B",
                f"{year:04d}-01-01T08:00:00.000004Z",
            ),
        ],
    )

    graph = adapter.discover_frequency_dfg(log)

    variants = adapter.discover_process_variants(log)

    assert transition_counts(graph) == {
        ("A", "B"): 1,
    }

    assert variants_by_sequence(variants) == {
        ("A", "B"): ("0001",),
    }


def test_discovery_with_extreme_timestamps_in_same_case(
    helpers,
):

    log = make_log(
        helpers,
        [
            (
                "0001",
                "A",
                "0001-01-01T00:00:00.000000Z",
            ),
            (
                "0001",
                "B",
                "9999-12-31T23:59:59.999999Z",
            ),
        ],
    )

    graph = adapter.discover_frequency_dfg(log)

    variants = adapter.discover_process_variants(log)

    assert transition_counts(graph) == {
        ("A", "B"): 1,
    }

    assert variants_by_sequence(variants) == {
        ("A", "B"): ("0001",),
    }


# =========================================================
# DETERMINISM AND IMMUTABILITY
# =========================================================


@pytest.mark.parametrize(
    "discover",
    [
        adapter.discover_frequency_dfg,
        adapter.discover_process_variants,
    ],
)
def test_repeated_discovery_is_deterministic(
    reference_log,
    discover,
):

    before = reference_log.model_dump_json()

    first = discover(reference_log)

    second = discover(reference_log)

    assert first == second

    assert reference_log.model_dump_json() == before

    with pytest.raises(FrozenInstanceError):

        first.event_count = 999


def test_graph_inventory_is_ordered(reference_log):

    graph = adapter.discover_frequency_dfg(
        reference_log
    )

    for entries in (
        graph.activities,
        graph.start_activities,
        graph.end_activities,
    ):

        activities = [
            item.activity for item in entries
        ]

        assert activities == sorted(activities)

    transitions = [
        item.transition
        for item in graph.transitions
    ]

    assert transitions == sorted(transitions)


def test_variants_inventory_is_ordered(reference_log):

    result = adapter.discover_process_variants(
        reference_log
    )

    sequences = [
        item.activities
        for item in result.variants
    ]

    assert sequences == sorted(sequences)

    assert all(
        item.case_ids == tuple(sorted(item.case_ids))
        for item in result.variants
    )


# =========================================================
# PM4PY OUTPUT NORMALIZATION
# =========================================================


def valid_raw_graph():

    return (
        {
            ("A", "B"): 2,
            ("B", "A"): 1,
        },
        {
            "A": 2,
            "C": 1,
        },
        {
            "A": 1,
            "B": 1,
            "C": 1,
        },
    )


def test_numpy_integral_frequencies_are_normalized(
    monkeypatch,
    reference_log,
):

    raw = tuple(
        {
            key: np.int64(count)
            for key, count in component.items()
        }
        for component in valid_raw_graph()
    )

    monkeypatch.setattr(
        adapter.pm4py,
        "discover_dfg",
        lambda frame: raw,
    )

    graph = adapter.discover_frequency_dfg(
        reference_log
    )

    for entries in (
        graph.activities,
        graph.transitions,
        graph.start_activities,
        graph.end_activities,
    ):

        assert all(
            type(item.count) is int
            for item in entries
        )


@pytest.mark.parametrize(
    "count",
    [
        0,
        -1,
        True,
        2.0,
        "2",
        float("nan"),
        float("inf"),
        np.bool_(True),
    ],
)
def test_invalid_library_frequency_is_rejected(
    monkeypatch,
    reference_log,
    count,
):

    raw = valid_raw_graph()

    raw[0][("A", "B")] = count

    monkeypatch.setattr(
        adapter.pm4py,
        "discover_dfg",
        lambda frame: raw,
    )

    with pytest.raises(
        adapter.InvalidDiscoveryResultError,
        match="invalid frequency count",
    ):

        adapter.discover_frequency_dfg(reference_log)


# =========================================================
# STRUCTURAL DISAGREEMENT
# =========================================================


@pytest.mark.parametrize(
    "component",
    [0, 1, 2],
)
def test_wrong_graph_frequencies_are_rejected(
    monkeypatch,
    reference_log,
    component,
):

    raw = valid_raw_graph()

    key = next(iter(raw[component]))

    raw[component][key] += 1

    monkeypatch.setattr(
        adapter.pm4py,
        "discover_dfg",
        lambda frame: raw,
    )

    with pytest.raises(
        adapter.InvalidDiscoveryResultError,
        match="frequencies differ from canonical oracle",
    ):

        adapter.discover_frequency_dfg(reference_log)


def test_unexpected_graph_transition_is_rejected(
    monkeypatch,
    reference_log,
):

    raw = valid_raw_graph()

    raw[0][("X", "Y")] = 1

    monkeypatch.setattr(
        adapter.pm4py,
        "discover_dfg",
        lambda frame: raw,
    )

    with pytest.raises(
        adapter.InvalidDiscoveryResultError,
        match="unexpected frequency key",
    ):

        adapter.discover_frequency_dfg(reference_log)


def test_missing_graph_transition_is_rejected(
    monkeypatch,
    reference_log,
):

    raw = valid_raw_graph()

    del raw[0][("B", "A")]

    monkeypatch.setattr(
        adapter.pm4py,
        "discover_dfg",
        lambda frame: raw,
    )

    with pytest.raises(
        adapter.InvalidDiscoveryResultError,
        match="frequencies differ",
    ):

        adapter.discover_frequency_dfg(reference_log)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {},
        ({}, {}),
        ({}, {}, {}, {}),
    ],
)
def test_invalid_dfg_result_structure(
    monkeypatch,
    reference_log,
    raw,
):

    monkeypatch.setattr(
        adapter.pm4py,
        "discover_dfg",
        lambda frame: raw,
    )

    with pytest.raises(
        adapter.InvalidDiscoveryResultError,
        match="unexpected result structure",
    ):

        adapter.discover_frequency_dfg(reference_log)


def test_invalid_dfg_frequency_mapping(
    monkeypatch,
    reference_log,
):

    monkeypatch.setattr(
        adapter.pm4py,
        "discover_dfg",
        lambda frame: ([], {}, {}),
    )

    with pytest.raises(
        adapter.InvalidDiscoveryResultError,
        match="expected a frequency mapping",
    ):

        adapter.discover_frequency_dfg(reference_log)


@pytest.mark.parametrize(
    "raw",
    [
        {
            ("A", "B", "A"): 2,
            ("A", "B"): 1,
            ("C",): 1,
        },
        {
            ("B", "A", "A"): 1,
            ("A", "B"): 1,
            ("C",): 1,
        },
        {
            ("A", "B", "A"): 1,
            ("A", "B"): 1,
        },
        {
            ("A", "B", "A"): 1,
            ("A", "B"): True,
            ("C",): 1,
        },
        {
            "A,B,A": 1,
            "A,B": 1,
            "C": 1,
        },
        [],
        None,
    ],
)
def test_invalid_variant_discovery_is_rejected(
    monkeypatch,
    reference_log,
    raw,
):

    monkeypatch.setattr(
        adapter.pm4py,
        "get_variants",
        lambda frame: raw,
    )

    with pytest.raises(
        adapter.InvalidDiscoveryResultError,
    ):

        adapter.discover_process_variants(reference_log)


# =========================================================
# EXECUTION FAILURE CLASSIFICATION
# =========================================================


@pytest.mark.parametrize(
    ("operation", "discover"),
    [
        (
            "discover_dfg",
            adapter.discover_frequency_dfg,
        ),
        (
            "get_variants",
            adapter.discover_process_variants,
        ),
    ],
)
def test_library_execution_failure_is_sanitized(
    monkeypatch,
    reference_log,
    operation,
    discover,
):

    def fail(frame):

        raise RuntimeError(
            "Confidential source value"
        )

    monkeypatch.setattr(
        adapter.pm4py,
        operation,
        fail,
    )

    with pytest.raises(
        adapter.MiningExecutionError,
        match="structural discovery execution failed",
    ) as error:

        discover(reference_log)

    assert "Confidential" not in str(error.value)


def test_memory_error_is_not_converted_to_analytical_failure(
    monkeypatch,
    reference_log,
):

    def fail(frame):

        raise MemoryError()

    monkeypatch.setattr(
        adapter.pm4py,
        "discover_dfg",
        fail,
    )

    with pytest.raises(MemoryError):

        adapter.discover_frequency_dfg(reference_log)


def test_dfg_failure_does_not_prevent_variant_discovery(
    monkeypatch,
    reference_log,
):

    def fail(frame):

        raise RuntimeError("Injected failure")

    monkeypatch.setattr(
        adapter.pm4py,
        "discover_dfg",
        fail,
    )

    with pytest.raises(adapter.MiningExecutionError):

        adapter.discover_frequency_dfg(reference_log)

    variants = adapter.discover_process_variants(
        reference_log
    )

    assert variants.case_count == 3

    assert len(variants.variants) == 3


@pytest.mark.parametrize(
    "discover",
    [
        adapter.discover_frequency_dfg,
        adapter.discover_process_variants,
    ],
)
@pytest.mark.parametrize(
    "invalid",
    [None, {}, []],
)
def test_noncanonical_input_rejected(
    discover,
    invalid,
):

    with pytest.raises(
        TypeError,
        match="Expected a validated CanonicalEventLog",
    ):

        discover(invalid)
