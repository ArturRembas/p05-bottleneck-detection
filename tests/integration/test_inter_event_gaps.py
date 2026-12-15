"""End-to-end observed inter-event gap verification."""

import math
import runpy

from pathlib import Path

import pytest

from pydantic import ValidationError

from core.mining import pm4py_adapter

from core.mining.context import prepare_mining_context

from core.mining.inter_event_gaps import (
    analyze_inter_event_gaps,
)

from core.models.capabilities import (
    Capability,
    CapabilityReport,
)

from core.models.mining import InterEventGapsResult


HERE = Path(__file__).resolve().parent

DFG = runpy.run_path(
    str(HERE / "test_frequency_dfg.py")
)

T0 = DFG["T0"]
T1 = DFG["T1"]
T2 = DFG["T2"]


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


def prepare(helpers, rows):

    return DFG["prepare"](helpers, rows)


def inventory(result):

    return {
        item.transition: item
        for item in result.transitions
    }


def reference_rows():

    return [
        ("0001", "Cutting", T0),
        (
            "0001",
            "Welding",
            "2026-10-01T08:02:00Z",
        ),
        ("0002", "Cutting", T0),
        (
            "0002",
            "Welding",
            "2026-10-01T08:10:00Z",
        ),
        ("0003", "Cutting", T0),
        (
            "0003",
            "Welding",
            "2026-10-01T08:03:00Z",
        ),
        ("0004", "Inspection", T0),
    ]


@pytest.fixture
def ingestion(helpers):

    return DFG["ingest_rows"](
        helpers,
        reference_rows(),
    )


@pytest.fixture
def context(ingestion):

    quality = DFG["assess"](ingestion)

    return prepare_mining_context(
        ingestion,
        quality.capability_report,
    )


# =========================================================
# INDEPENDENT NUMERICAL ORACLES
# =========================================================


def test_reference_gap_distribution(context):

    result = analyze_inter_event_gaps(context)

    assert result.event_count == 7
    assert result.case_count == 4

    assert result.support.eligible_count == 3
    assert result.support.denominator == 3
    assert result.support.distinct_case_count == 3

    assert result.support.evidence_status == "available"
    assert result.support.coverage_ratio == 1.0

    target, = result.transitions

    assert target.transition == (
        "Cutting",
        "Welding",
    )

    assert target.support.eligible_count == 3
    assert target.support.distinct_case_count == 3

    assert [
        item.duration_seconds
        for item in target.evidence
    ] == [120, 600, 180]

    statistics = target.statistics

    assert statistics.count == 3
    assert statistics.sum_seconds == 900
    assert statistics.mean_seconds == 300
    assert statistics.median_seconds == 180
    assert statistics.min_seconds == 120
    assert statistics.max_seconds == 600

    assert statistics.sample_std_seconds == pytest.approx(
        math.sqrt(68_400)
    )

    assert statistics.positive_count == 3
    assert statistics.zero_count == 0
    assert statistics.positive_fraction == 1.0


def test_zero_gaps_are_included_in_statistics(helpers):

    ctx = prepare(helpers, [
        ("0001", "A", T0),
        ("0001", "B", T0),
        ("0002", "A", T0),
        ("0002", "B", T0),
        ("0003", "A", T0),
        (
            "0003",
            "B",
            "2026-10-01T08:00:09Z",
        ),
    ])

    result = analyze_inter_event_gaps(ctx)

    target, = result.transitions

    statistics = target.statistics

    assert statistics.count == 3
    assert statistics.zero_count == 2
    assert statistics.positive_count == 1

    assert statistics.sum_seconds == 9
    assert statistics.mean_seconds == 3
    assert statistics.median_seconds == 0

    assert statistics.positive_fraction == pytest.approx(
        1 / 3
    )

    assert statistics.sample_std_seconds == pytest.approx(
        math.sqrt(27)
    )

    assert target.support.evidence_status == "partial"
    assert target.support.coverage_ratio == 1.0


def test_single_interval_has_undefined_sample_deviation(
    helpers,
):

    ctx = prepare(helpers, [
        ("0001", "A", T0),
        ("0001", "B", T1),
    ])

    result = analyze_inter_event_gaps(ctx)

    target, = result.transitions

    assert target.statistics.count == 1

    assert target.statistics.mean_seconds == 3600

    assert target.statistics.sample_std_seconds is None

    assert target.support.distinct_case_count == 1


def test_microsecond_precision(helpers):

    ctx = prepare(helpers, [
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
    ])

    target, = analyze_inter_event_gaps(
        ctx
    ).transitions

    gap, = target.evidence

    assert gap.duration_microseconds == 3
    assert gap.duration_seconds == 0.000003

    assert gap.source_event_index == 1
    assert gap.target_event_index == 0

    assert target.statistics.mean_seconds == 0.000003


def test_exact_gap_across_full_calendar_range(helpers):

    ctx = prepare(helpers, [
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
    ])

    target, = analyze_inter_event_gaps(
        ctx
    ).transitions

    gap, = target.evidence

    expected = (
        3_652_059 * 86_400_000_000 - 1
    )

    assert gap.duration_microseconds == expected

    assert target.statistics.mean_seconds == (
        expected / 1_000_000
    )


# =========================================================
# STRUCTURAL CONSERVATION
# =========================================================


def test_gaps_do_not_cross_case_boundaries(helpers):

    ctx = prepare(helpers, [
        ("0002", "X", T0),
        ("0001", "B", T1),
        ("0001", "A", T0),
        ("0002", "Y", T2),
    ])

    result = analyze_inter_event_gaps(ctx)

    targets = inventory(result)

    assert set(targets) == {
        ("A", "B"),
        ("X", "Y"),
    }

    assert targets[
        ("A", "B")
    ].statistics.mean_seconds == 3600

    assert targets[
        ("X", "Y")
    ].statistics.mean_seconds == 7200

    assert result.support.eligible_count == 2


def test_repeated_transition_counts_distinct_cases(
    helpers,
):

    ctx = prepare(helpers, [
        ("0001", "A", T0),
        ("0001", "B", T1),
        (
            "0001",
            "A",
            "2026-10-01T09:30:00Z",
        ),
        ("0001", "B", T2),
        ("0002", "A", T0),
        ("0002", "B", T1),
    ])

    result = analyze_inter_event_gaps(ctx)

    target = inventory(result)[("A", "B")]

    assert target.support.eligible_count == 3

    assert target.support.distinct_case_count == 2

    assert target.support.denominator == 3

    assert result.support.eligible_count == 4

    assert result.support.distinct_case_count == 2


@pytest.mark.parametrize(
    "rows",
    [
        [
            ("0001", "A", T0),
        ],
        [
            ("0001", "A", T0),
            ("0002", "B", T1),
            ("0003", "C", T2),
        ],
    ],
)
def test_singleton_only_inventory(helpers, rows):

    ctx = prepare(helpers, rows)

    result = analyze_inter_event_gaps(ctx)

    assert result.transitions == ()

    assert result.event_count == len(rows)
    assert result.case_count == len(rows)

    assert result.support.eligible_count == 0
    assert result.support.denominator == 0
    assert result.support.distinct_case_count == 0

    assert result.support.coverage_ratio is None

    assert result.support.evidence_status == (
        "unavailable"
    )


def test_self_loops_and_duplicates_are_preserved(helpers):

    ctx = prepare(helpers, [
        ("0001", "A", T0),
        ("0001", "A", T0),
        ("0001", "A", T1),
    ])

    result = analyze_inter_event_gaps(ctx)

    target, = result.transitions

    assert target.transition == ("A", "A")

    assert target.support.eligible_count == 2

    assert [
        gap.duration_seconds
        for gap in target.evidence
    ] == [0, 3600]

    assert [
        (
            gap.source_event_index,
            gap.target_event_index,
        )
        for gap in target.evidence
    ] == [(0, 1), (1, 2)]

    assert target.support.evidence_status == "partial"


# =========================================================
# ASSESSMENT AND PROVENANCE
# =========================================================


def test_global_restrictions_preserved_for_targets(
    helpers,
):

    ctx = prepare(helpers, [
        ("0001", "Z", T0),
        ("0001", "A", T0),
        ("0002", "X", T0),
        ("0002", "Y", T1),
    ])

    result = analyze_inter_event_gaps(ctx)

    original = ctx.assessment_for(
        Capability.INTER_EVENT_GAPS
    )

    assert original.evidence_status == "partial"

    assert result.support.limitations == (
        original.limitations
    )

    assert result.support.coverage_ratio == 1.0

    assert set(inventory(result)) == {
        ("Z", "A"),
        ("X", "Y"),
    }

    for target in result.transitions:

        assert target.support.evidence_status == (
            "partial"
        )

        assert target.support.coverage_ratio == 1.0

        assert set(original.limitations).issubset(
            target.support.limitations
        )

        assert any(
            "target-local attribution" in message
            for message in target.support.limitations
        )


def test_gap_provenance_matches_prepared_context(context):

    result = analyze_inter_event_gaps(context)

    original = context.assessment_for(
        Capability.INTER_EVENT_GAPS
    )

    assert result.support.coverage == original.coverage

    assert result.support.evidence_status == (
        original.evidence_status
    )

    assert result.support.limitations == (
        original.limitations
    )

    assert result.provenance.view == "canonical_event"

    assert result.provenance.algorithm_id == (
        "inter-event-gaps"
    )

    assert result.provenance.algorithm_version == (
        "0.1.0"
    )

    assert result.provenance.canonical_log_sha256 == (
        context.mapping_context.canonical_log_sha256
    )

    assert result.provenance.mapping_revision_fingerprint == (
        context.mapping_context.revision_fingerprint
    )

    assert result.provenance.quality_provenance == (
        context.capability_report.provenance
    )

    assert result.provenance.capability_report_ref == (
        context.capability_report.capability_report_ref
    )

    assert original.implementation_status == (
        "not_implemented"
    )


# =========================================================
# INVALID INPUTS AND ASSESSMENTS
# =========================================================


def test_non_context_input_rejected():

    with pytest.raises(
        TypeError,
        match="Expected a prepared MiningContext",
    ):

        analyze_inter_event_gaps(None)


def modified_context(ingestion, context, **changes):

    payload = context.capability_report.model_dump(
        mode="python"
    )

    for assessment in payload["assessments"]:

        if assessment["capability"] == (
            Capability.INTER_EVENT_GAPS
        ):

            assessment.update(changes)

    report = CapabilityReport.model_validate(
        payload
    )

    return prepare_mining_context(
        ingestion,
        report,
    )


@pytest.mark.parametrize(
    "coverage",
    [
        {
            "unit": "event",
            "eligible_count": 3,
            "denominator": 3,
        },
        {
            "unit": "adjacent_pair",
            "eligible_count": 4,
            "denominator": 4,
        },
    ],
)
def test_inconsistent_assessment_rejected(
    ingestion,
    context,
    coverage,
):

    ctx = modified_context(
        ingestion,
        context,
        coverage=coverage,
    )

    with pytest.raises(ValidationError):

        analyze_inter_event_gaps(ctx)


def test_missing_assessment_coverage_rejected(
    ingestion,
    context,
):

    ctx = modified_context(
        ingestion,
        context,
        coverage=None,
    )

    with pytest.raises(
        ValueError,
        match="requires explicit evidence coverage",
    ):

        analyze_inter_event_gaps(ctx)


# =========================================================
# LIBRARY INDEPENDENCE AND REPRODUCIBILITY
# =========================================================


def test_gap_analysis_does_not_depend_on_pm4py(
    monkeypatch,
    context,
):

    def unexpected_call(*args, **kwargs):

        pytest.fail(
            "Gap analysis unexpectedly invoked PM4Py"
        )

    for name in (
        "discover_dfg",
        "discover_performance_dfg",
        "get_variants",
    ):

        monkeypatch.setattr(
            pm4py_adapter.pm4py,
            name,
            unexpected_call,
        )

    result = analyze_inter_event_gaps(context)

    assert result.support.eligible_count == 3


def test_gap_analysis_round_trip_and_reproducibility(
    context,
):

    before_log = context.log.model_dump_json()

    before_report = (
        context.capability_report.model_dump_json()
    )

    first = analyze_inter_event_gaps(context)

    second = analyze_inter_event_gaps(context)

    assert first == second

    serialized = first.model_dump_json()

    assert second.model_dump_json() == serialized

    restored = InterEventGapsResult.model_validate_json(
        serialized
    )

    assert restored == first

    assert restored.model_dump_json() == serialized

    assert "NaN" not in serialized
    assert "Infinity" not in serialized

    assert context.log.model_dump_json() == before_log

    assert (
        context.capability_report.model_dump_json()
        == before_report
    )

    with pytest.raises(ValidationError):

        restored.event_count = 999


# =========================================================
# REAL CROSS-RESULT INTEGRATION
# =========================================================


from core.mining.frequency_dfg import (
    analyze_frequency_dfg,
)

from core.mining.variants import (
    analyze_process_variants,
)

from core.mining.repetitions import (
    analyze_observed_repetitions,
)

from core.models.mining_outcomes import AnalysisOutcome

from core.models.mining_result import MiningResult


STRUCTURAL_AND_GAP_ALGORITHMS = {
    Capability.FREQUENCY_DFG:
        analyze_frequency_dfg,

    Capability.PROCESS_VARIANTS:
        analyze_process_variants,

    Capability.OBSERVED_REPETITIONS:
        analyze_observed_repetitions,

    Capability.INTER_EVENT_GAPS:
        analyze_inter_event_gaps,
}


def integrated_result(ingestion, algorithms):

    quality = DFG["assess"](ingestion)

    original = quality.capability_report

    payload = original.model_dump(mode="python")

    payload["capability_report_ref"] = (
        "synthetic-mining-execution-report"
    )

    # Test-only implementation inventory.
    # The actual service inventory belongs to WP-M2-05.11.

    for item in payload["assessments"]:

        if item["capability"] in algorithms:

            item["implementation_status"] = (
                "implemented"
            )

    execution = CapabilityReport.model_validate(
        payload
    )

    context = prepare_mining_context(
        ingestion,
        execution,
    )

    outcomes = []

    for capability in Capability:

        assessment = context.assessment_for(
            capability
        )

        algorithm = algorithms.get(capability)

        if algorithm is None:

            outcomes.append(
                AnalysisOutcome(
                    assessment=assessment,
                    status="skipped_not_implemented",
                )
            )

        else:

            outcomes.append(
                AnalysisOutcome(
                    assessment=assessment,
                    status="completed",
                    result=algorithm(context),
                )
            )

    return MiningResult(
        original_capability_report=original,
        execution_capability_report=execution,
        canonical_log_sha256=(
            context.mapping_context.canonical_log_sha256
        ),
        mapping_revision_fingerprint=(
            context.mapping_context.revision_fingerprint
        ),
        event_count=len(context.log.events),
        case_count=len({
            event.case_id
            for event in context.log.events
        }),
        outcomes=tuple(outcomes),
    )


@pytest.mark.parametrize(
    "rows",
    [
        DFG["REFERENCE_ROWS"],
        [
            ("0001", "A", T0),
            ("0001", "A", T0),
            ("0001", "B", T1),
            ("0002", "C", T0),
        ],
        [
            ("0001", "A", T0),
            ("0002", "B", T0),
        ],
    ],
)
def test_real_structural_and_gap_integration(
    helpers,
    rows,
):

    ingestion = DFG["ingest_rows"](
        helpers,
        rows,
    )

    result = integrated_result(
        ingestion,
        STRUCTURAL_AND_GAP_ALGORITHMS,
    )

    assert not result.has_failures

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 4

    graph = result.outcome_for(
        Capability.FREQUENCY_DFG
    ).result

    gaps = result.outcome_for(
        Capability.INTER_EVENT_GAPS
    ).result

    variants = result.outcome_for(
        Capability.PROCESS_VARIANTS
    ).result

    repetitions = result.outcome_for(
        Capability.OBSERVED_REPETITIONS
    ).result

    expected = {
        item.transition: item.count
        for item in graph.transitions
    }

    observed = {
        item.transition: item.support.eligible_count
        for item in gaps.transitions
    }

    assert expected == observed

    assert graph.adjacent_pair_count == (
        gaps.support.eligible_count
    )

    assert graph.support.distinct_case_count == (
        gaps.support.distinct_case_count
    )

    assert variants.event_count == gaps.event_count

    assert repetitions.event_count == gaps.event_count

    serialized = result.model_dump_json()

    restored = MiningResult.model_validate_json(
        serialized
    )

    assert restored == result

    assert restored.model_dump_json() == serialized

    assert all(
        item.implementation_status == "not_implemented"
        for item
        in result.original_capability_report.assessments
    )
