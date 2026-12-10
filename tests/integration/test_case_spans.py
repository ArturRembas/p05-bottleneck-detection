"""End-to-end observed case-span analysis verification."""

import runpy

from pathlib import Path

import pytest

from pydantic import ValidationError

from core.mining import pm4py_adapter

from core.mining.case_spans import (
    analyze_observed_case_spans,
)

from core.mining.context import prepare_mining_context

from core.models.capabilities import (
    Capability,
    CapabilityReport,
)

from core.models.mining import CaseSpanResult


HERE = Path(__file__).resolve().parent

GAPS = runpy.run_path(
    str(HERE / "test_inter_event_gaps.py")
)

DFG = GAPS["DFG"]

T0 = DFG["T0"]
T1 = DFG["T1"]
T2 = DFG["T2"]

REFERENCE_ROWS = DFG["REFERENCE_ROWS"]


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


def prepare(helpers, rows):

    return DFG["prepare"](helpers, rows)


@pytest.fixture
def ingestion(helpers):

    return DFG["ingest_rows"](
        helpers,
        REFERENCE_ROWS,
    )


@pytest.fixture
def context(ingestion):

    quality = DFG["assess"](ingestion)

    return prepare_mining_context(
        ingestion,
        quality.capability_report,
    )


def inventory(result):

    return {
        item.case_id: item
        for item in result.spans
    }


# =========================================================
# INDEPENDENT NUMERICAL ORACLES
# =========================================================


def test_reference_case_span_distribution(context):

    result = analyze_observed_case_spans(context)

    assert result.event_count == 6
    assert result.case_count == 3

    assert result.support.eligible_count == 3
    assert result.support.denominator == 3
    assert result.support.distinct_case_count == 3

    assert result.support.coverage_ratio == 1.0

    assert result.support.evidence_status == "available"

    spans = inventory(result)

    assert {
        case_id: span.duration_seconds
        for case_id, span in spans.items()
    } == {
        "0001": 7200,
        "0002": 3600,
        "0003": 0,
    }

    assert spans["0001"].event_count == 3
    assert spans["0002"].event_count == 2
    assert spans["0003"].event_count == 1

    assert spans["0001"].first_event_index == 0
    assert spans["0001"].last_event_index == 2

    assert spans["0002"].first_event_index == 3
    assert spans["0002"].last_event_index == 4

    assert spans["0003"].first_event_index == 5
    assert spans["0003"].last_event_index == 5

    statistics = result.statistics

    assert statistics.count == 3
    assert statistics.sum_seconds == 10800
    assert statistics.mean_seconds == 3600
    assert statistics.median_seconds == 3600
    assert statistics.min_seconds == 0
    assert statistics.max_seconds == 7200
    assert statistics.sample_std_seconds == 3600

    assert statistics.positive_count == 2
    assert statistics.zero_count == 1

    assert statistics.positive_fraction == pytest.approx(
        2 / 3
    )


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
def test_singleton_cases_contribute_zero_samples(
    helpers, rows,
):

    ctx = prepare(helpers, rows)

    result = analyze_observed_case_spans(ctx)

    assert result.case_count == len(rows)

    assert result.support.eligible_count == len(rows)
    assert result.support.denominator == len(rows)

    assert result.support.coverage_ratio == 1.0

    assert result.support.evidence_status == "available"

    assert result.statistics.count == len(rows)
    assert result.statistics.sum_seconds == 0
    assert result.statistics.mean_seconds == 0
    assert result.statistics.median_seconds == 0
    assert result.statistics.zero_count == len(rows)
    assert result.statistics.positive_count == 0

    expected_std = (
        None
        if len(rows) == 1
        else 0
    )

    assert result.statistics.sample_std_seconds == (
        expected_std
    )

    for span in result.spans:

        assert span.event_count == 1

        assert span.first_event_index == (
            span.last_event_index
        )

        assert span.first_timestamp == (
            span.last_timestamp
        )

        assert span.duration_microseconds == 0


def test_coincident_timestamps_preserve_zero_span(helpers):

    ctx = prepare(helpers, [
        ("0001", "Z", T0),
        ("0001", "A", T0),
        ("0001", "B", T0),
    ])

    result = analyze_observed_case_spans(ctx)

    span, = result.spans

    assert span.event_count == 3

    assert span.first_event_index == 0
    assert span.last_event_index == 2

    assert span.duration_microseconds == 0

    assert result.statistics.count == 1

    assert result.support.evidence_status == "available"

    assert ctx.assessment_for(
        Capability.INTER_EVENT_GAPS
    ).evidence_status == "partial"


def test_case_boundaries_follow_canonical_time_order(
    helpers,
):

    ctx = prepare(helpers, [
        ("0002", "Y", T2),
        ("0001", "B", T1),
        ("0002", "X", T0),
        ("0001", "A", T0),
    ])

    result = analyze_observed_case_spans(ctx)

    spans = inventory(result)

    assert tuple(
        span.case_id
        for span in result.spans
    ) == ("0001", "0002")

    assert spans["0001"].first_event_index == 3
    assert spans["0001"].last_event_index == 1

    assert spans["0002"].first_event_index == 2
    assert spans["0002"].last_event_index == 0

    assert spans["0001"].duration_seconds == 3600
    assert spans["0002"].duration_seconds == 7200


def test_full_canonical_calendar_range(helpers):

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

    result = analyze_observed_case_spans(ctx)

    span, = result.spans

    expected = (
        3_652_059 * 86_400_000_000 - 1
    )

    assert span.duration_microseconds == expected

    assert result.statistics.mean_seconds == (
        expected / 1_000_000
    )

    assert result.statistics.sample_std_seconds is None


def test_case_span_microsecond_precision(helpers):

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

    result = analyze_observed_case_spans(ctx)

    span, = result.spans

    assert span.duration_microseconds == 3

    assert span.duration_seconds == 0.000003

    assert result.statistics.mean_seconds == 0.000003

    assert span.first_event_index == 1
    assert span.last_event_index == 0


def test_equivalent_offsets_have_zero_observed_span(
    helpers,
):

    ctx = prepare(helpers, [
        (
            "0001",
            "A",
            "2026-10-01T10:00:00+02:00",
        ),
        (
            "0001",
            "B",
            "2026-10-01T03:00:00-05:00",
        ),
    ])

    result = analyze_observed_case_spans(ctx)

    span, = result.spans

    assert span.first_timestamp == span.last_timestamp

    assert span.duration_microseconds == 0

    assert result.statistics.zero_count == 1


def test_potential_duplicates_remain_in_event_population(
    helpers,
):

    ctx = prepare(helpers, [
        ("0001", "A", T0),
        ("0001", "A", T0),
        ("0001", "B", T1),
    ])

    result = analyze_observed_case_spans(ctx)

    span, = result.spans

    assert result.event_count == 3

    assert span.event_count == 3

    assert span.first_event_index == 0
    assert span.last_event_index == 2

    assert span.duration_seconds == 3600

    assert result.support.eligible_count == 1

    assert result.support.evidence_status == "available"


# =========================================================
# ASSESSMENT AND PROVENANCE
# =========================================================


def test_span_assessment_and_provenance_preserved(
    context,
):

    result = analyze_observed_case_spans(context)

    original = context.assessment_for(
        Capability.OBSERVED_CASE_SPAN
    )

    assert result.support.coverage == original.coverage

    assert result.support.evidence_status == (
        original.evidence_status
    )

    assert result.support.limitations == (
        original.limitations
    )

    provenance = result.provenance

    assert provenance.view == "canonical_event"

    assert provenance.algorithm_id == (
        "observed-case-span"
    )

    assert provenance.algorithm_version == "0.1.0"

    assert provenance.canonical_log_sha256 == (
        context.mapping_context.canonical_log_sha256
    )

    assert provenance.mapping_revision_fingerprint == (
        context.mapping_context.revision_fingerprint
    )

    assert provenance.quality_provenance == (
        context.capability_report.provenance
    )

    assert provenance.capability_report_ref == (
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

        analyze_observed_case_spans(None)


def modified_context(ingestion, context, **changes):

    payload = context.capability_report.model_dump(
        mode="python"
    )

    for assessment in payload["assessments"]:

        if assessment["capability"] == (
            Capability.OBSERVED_CASE_SPAN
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
            "unit": "case",
            "eligible_count": 4,
            "denominator": 4,
        },
    ],
)
def test_inconsistent_span_assessment_rejected(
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

        analyze_observed_case_spans(ctx)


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

        analyze_observed_case_spans(ctx)


# =========================================================
# LIBRARY INDEPENDENCE AND REPRODUCIBILITY
# =========================================================


def test_case_span_analysis_does_not_invoke_pm4py(
    monkeypatch,
    context,
):

    def unexpected_call(*args, **kwargs):

        pytest.fail(
            "Case-span analysis unexpectedly invoked PM4Py"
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

    result = analyze_observed_case_spans(context)

    assert result.statistics.count == 3


def test_case_span_round_trip_and_reproducibility(
    context,
):

    before_log = context.log.model_dump_json()

    before_report = (
        context.capability_report.model_dump_json()
    )

    first = analyze_observed_case_spans(context)

    second = analyze_observed_case_spans(context)

    assert first == second

    serialized = first.model_dump_json()

    assert second.model_dump_json() == serialized

    restored = CaseSpanResult.model_validate_json(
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

        restored.case_count = 999


# =========================================================
# REAL CROSS-RESULT INTEGRATION
# =========================================================


from collections import Counter

from core.models.mining_result import MiningResult


STRUCTURAL_AND_TEMPORAL_ALGORITHMS = {
    **GAPS["STRUCTURAL_AND_GAP_ALGORITHMS"],

    Capability.OBSERVED_CASE_SPAN:
        analyze_observed_case_spans,
}


@pytest.mark.parametrize(
    "rows",
    [
        REFERENCE_ROWS,

        [
            ("0001", "A", T0),
            ("0001", "A", T0),
            ("0001", "B", T1),
            ("0002", "C", T0),
        ],

        [
            ("0001", "A", T0),
            ("0002", "B", T1),
            ("0003", "C", T2),
        ],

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
            (
                "0002",
                "A",
                "2026-10-01T08:00:00.000001Z",
            ),
            (
                "0002",
                "B",
                "2026-10-01T08:00:00.000004Z",
            ),
        ],
    ],
)
def test_real_structural_and_temporal_integration(
    helpers,
    rows,
):

    ingestion = DFG["ingest_rows"](
        helpers,
        rows,
    )

    result = GAPS["integrated_result"](
        ingestion,
        STRUCTURAL_AND_TEMPORAL_ALGORITHMS,
    )

    assert not result.has_failures

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 5

    gaps = result.outcome_for(
        Capability.INTER_EVENT_GAPS
    ).result

    spans = result.outcome_for(
        Capability.OBSERVED_CASE_SPAN
    ).result

    variants = result.outcome_for(
        Capability.PROCESS_VARIANTS
    ).result

    gap_sums = Counter()

    gap_counts = Counter()

    for transition in gaps.transitions:

        for gap in transition.evidence:

            gap_sums[gap.case_id] += (
                gap.duration_microseconds
            )

            gap_counts[gap.case_id] += 1

    expected_populations = {
        case_id: len(variant.activities)
        for variant in variants.variants
        for case_id in variant.case_ids
    }

    assert set(expected_populations) == {
        span.case_id
        for span in spans.spans
    }

    for span in spans.spans:

        assert span.duration_microseconds == (
            gap_sums[span.case_id]
        )

        assert span.event_count - 1 == (
            gap_counts[span.case_id]
        )

        assert span.event_count == (
            expected_populations[span.case_id]
        )

    assert sum(
        span.duration_microseconds
        for span in spans.spans
    ) == sum(gap_sums.values())

    assert sum(
        span.event_count
        for span in spans.spans
    ) == result.event_count

    assert spans.support.eligible_count == (
        result.case_count
    )

    assert spans.support.distinct_case_count == (
        result.case_count
    )

    assert gaps.support.eligible_count == (
        result.event_count - result.case_count
    )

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
