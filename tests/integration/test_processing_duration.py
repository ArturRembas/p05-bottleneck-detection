"""End-to-end occurrence processing-duration verification."""

import math
import runpy

from pathlib import Path

import pytest

from pydantic import ValidationError

from core.capabilities import temporal

from core.mining.context import prepare_mining_context

from core.mining.occurrence_performance import (
    analyze_occurrence_performance,
)

from core.mining.processing_duration import (
    analyze_processing_duration,
)

from core.mining.temporal_context import (
    prepare_temporal_mining_context,
)

from core.models.capabilities import (
    Capability,
    CapabilityReport,
)

from core.models.mining import OccurrencePerformanceResult

from core.models.mining_outcomes import AnalysisOutcome
from core.models.mining_result import MiningResult


HERE = Path(__file__).resolve().parent

TC = runpy.run_path(
    str(HERE / "test_temporal_mining_context.py")
)

SPANS = runpy.run_path(
    str(HERE / "test_case_spans.py")
)

DFG = TC["DFG"]

QUEUE = TC["QUEUE"]
START = TC["START"]
COMPLETE = TC["COMPLETE"]


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


def prepare(ingestion):

    mining, quality = TC["prepare"](ingestion)

    return prepare_temporal_mining_context(
        mining,
        quality,
    )


def inline(helpers, rows):

    return TC["ingest"](
        helpers,
        rows,
        optional_fields=(
            "activity_instance_id",
            "start_timestamp",
            "queue_entry",
        ),
    )


def lifecycle(helpers, rows):

    return TC["ingest"](
        helpers,
        rows,
        optional_fields=(
            "activity_instance_id",
            "lifecycle",
            "start_timestamp",
        ),
        semantics="lifecycle",
        correlation_rule="case_activity_instance",
    )


def inventory(result):

    return {
        item.activity: item
        for item in result.activities
    }


@pytest.fixture
def context(helpers):

    return prepare(
        TC["inline_ingestion"](helpers)
    )


# =========================================================
# VERIFIED INPUT PROFILES
# =========================================================


def test_completion_only_preserves_unavailable_activities(
    helpers,
):

    ingestion = DFG["ingest_rows"](
        helpers,
        DFG["REFERENCE_ROWS"],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    assert result.event_count == 6
    assert result.case_count == 3

    assert result.candidate_occurrence_count == 6

    assert result.support.eligible_count == 0
    assert result.support.denominator == 6

    assert result.support.coverage_ratio == 0.0

    assert result.support.evidence_status == "unavailable"

    targets = inventory(result)

    assert set(targets) == {"A", "B", "C"}

    assert {
        name: item.candidate_occurrence_count
        for name, item in targets.items()
    } == {
        "A": 3,
        "B": 2,
        "C": 1,
    }

    for item in targets.values():

        assert item.statistics is None
        assert item.evidence == ()

        assert item.support.eligible_count == 0

        assert item.support.evidence_status == "unavailable"

        assert item.support.limitations


def test_inline_processing_distribution(context):

    result = analyze_processing_duration(context)

    assert result.metric == Capability.PROCESSING_DURATION

    assert result.event_count == 2
    assert result.case_count == 2

    assert result.candidate_occurrence_count == 2

    assert result.support.eligible_count == 1
    assert result.support.denominator == 2

    assert result.support.distinct_case_count == 1

    assert result.support.coverage_ratio == 0.5

    assert result.support.evidence_status == "partial"

    targets = inventory(result)

    welding = targets["Welding"]

    inspection = targets["Inspection"]

    assert welding.statistics.count == 1

    assert welding.statistics.mean_seconds == 600

    assert welding.statistics.sample_std_seconds is None

    assert welding.support.evidence_status == "available"

    assert welding.support.coverage_ratio == 1.0

    assert inspection.statistics is None

    assert inspection.support.evidence_status == "unavailable"

    interval, = welding.evidence

    assert interval.duration_microseconds == 600_000_000

    assert interval.occurrence.source_event_indices == (0,)


def test_lifecycle_and_inline_processing_are_equivalent(
    helpers,
    context,
):

    inline_result = analyze_processing_duration(context)

    lifecycle_context = prepare(
        TC["lifecycle_ingestion"](helpers)
    )

    lifecycle_result = analyze_processing_duration(
        lifecycle_context
    )

    first = inventory(inline_result)["Welding"]

    second = inventory(lifecycle_result)["Welding"]

    assert first.statistics == second.statistics

    assert first.support == second.support

    assert lifecycle_result.event_count == 3

    assert lifecycle_result.candidate_occurrence_count == 1

    assert lifecycle_result.support.eligible_count == 1

    assert lifecycle_result.support.denominator == 1

    interval, = second.evidence

    assert interval.occurrence.source_event_indices == (
        0, 1, 2,
    )


def test_uncorrelated_lifecycle_denominator_is_unknown(
    helpers,
):

    ctx = prepare(
        TC["lifecycle_ingestion"](
            helpers,
            correlated=False,
        )
    )

    result = analyze_processing_duration(ctx)

    assert result.candidate_occurrence_count == 3

    assert result.support.eligible_count == 0

    assert result.support.denominator is None

    assert result.support.coverage_ratio is None

    assert result.support.evidence_status == "unavailable"

    target, = result.activities

    assert target.candidate_occurrence_count == 3

    assert target.support.denominator is None

    assert target.statistics is None


def test_unknown_local_denominator_propagates_globally(
    helpers,
):

    ingestion = lifecycle(
        helpers,
        [
            ("0001", "Welding", START, "W01", "start", ""),
            ("0001", "Welding", COMPLETE, "W01", "complete", ""),
            ("0002", "Inspection", COMPLETE, "", "complete", ""),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    targets = inventory(result)

    welding = targets["Welding"]
    inspection = targets["Inspection"]

    assert welding.statistics.mean_seconds == 600

    assert welding.support.denominator == 1

    assert welding.support.evidence_status == "available"

    assert inspection.statistics is None

    assert inspection.support.denominator is None

    assert inspection.support.evidence_status == "unavailable"

    assert result.candidate_occurrence_count == 2

    assert result.support.eligible_count == 1

    assert result.support.denominator is None

    assert result.support.coverage_ratio is None

    assert result.support.evidence_status == "partial"


# =========================================================
# INDEPENDENT NUMERICAL ORACLES
# =========================================================


def test_zero_processing_samples_are_not_missing(helpers):

    ingestion = inline(
        helpers,
        [
            ("0001", "A", START, "A01", START, ""),
            ("0002", "A", START, "A02", START, ""),
            (
                "0003",
                "A",
                "2026-10-01T08:05:09Z",
                "A03",
                START,
                "",
            ),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    target, = result.activities

    stats = target.statistics

    assert stats.count == 3

    assert stats.sum_seconds == 9
    assert stats.mean_seconds == 3
    assert stats.median_seconds == 0

    assert stats.min_seconds == 0
    assert stats.max_seconds == 9

    assert stats.zero_count == 2
    assert stats.positive_count == 1

    assert stats.positive_fraction == pytest.approx(
        1 / 3
    )

    assert stats.sample_std_seconds == pytest.approx(
        math.sqrt(27)
    )

    assert target.support.eligible_count == 3

    assert target.support.evidence_status == "available"


def test_processing_microsecond_precision(helpers):

    ingestion = inline(
        helpers,
        [
            (
                "0001",
                "A",
                "2026-10-01T08:00:00.000004Z",
                "A01",
                "2026-10-01T08:00:00.000001Z",
                "",
            ),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    target, = result.activities

    interval, = target.evidence

    assert interval.duration_microseconds == 3

    assert target.statistics.mean_seconds == 0.000003


def test_processing_full_calendar_range(helpers):

    ingestion = inline(
        helpers,
        [
            (
                "0001",
                "A",
                "9999-12-31T23:59:59.999999Z",
                "A01",
                "0001-01-01T00:00:00.000000Z",
                "",
            ),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    target, = result.activities

    interval, = target.evidence

    expected = (
        3_652_059 * 86_400_000_000 - 1
    )

    assert interval.duration_microseconds == expected

    assert target.statistics.mean_seconds == (
        expected / 1_000_000
    )

    assert target.statistics.sample_std_seconds is None


# =========================================================
# PAIR-LOCAL ELIGIBILITY
# =========================================================


def test_waiting_conflict_does_not_invalidate_processing(
    helpers,
):

    ingestion = inline(
        helpers,
        [
            (
                "0001",
                "Welding",
                COMPLETE,
                "W01",
                START,
                COMPLETE,
            ),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    target, = result.activities

    interval, = target.evidence

    assert interval.occurrence.waiting_status == (
        "contradictory"
    )

    assert target.statistics.mean_seconds == 600

    assert target.support.eligible_count == 1

    assert target.support.evidence_status == "available"


def test_contradictory_processing_is_not_clipped_to_zero(
    helpers,
):

    ingestion = inline(
        helpers,
        [
            (
                "0001",
                "Welding",
                QUEUE,
                "W01",
                START,
                QUEUE,
            ),
        ],
    )

    ctx = prepare(ingestion)

    result = analyze_processing_duration(ctx)

    target, = result.activities

    assert target.statistics is None

    assert target.evidence == ()

    assert target.support.eligible_count == 0

    assert target.support.evidence_status == "unavailable"

    assert any(
        "contradictory" in message
        for message in target.support.limitations
    )

    # Shared-engine compatibility only.
    # The complete waiting analysis is verified in WP-M2-05.9.

    waiting = analyze_occurrence_performance(
        ctx,
        Capability.QUEUE_WAITING_TIME,
    )

    waiting_target, = waiting.activities

    assert waiting_target.statistics.mean_seconds == 300


def test_conflicting_start_endpoints_are_not_selected(
    helpers,
):

    ingestion = lifecycle(
        helpers,
        [
            (
                "0001", "Welding", START,
                "W01", "start", "",
            ),
            (
                "0001", "Welding", COMPLETE,
                "W01", "complete", QUEUE,
            ),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    target, = result.activities

    assert target.statistics is None

    assert target.evidence == ()

    assert target.support.eligible_count == 0

    assert any(
        "ambiguous" in message
        for message in target.support.limitations
    )


# =========================================================
# REDUNDANT ENDPOINT LIMITATIONS
# =========================================================


def test_invalid_redundant_endpoint_preserves_valid_duration(
    helpers,
):

    ctx = prepare(
        TC["lifecycle_ingestion"](
            helpers,
            invalid_redundant=True,
        )
    )

    result = analyze_processing_duration(ctx)

    target, = result.activities

    assert target.statistics.mean_seconds == 600

    assert target.support.eligible_count == 1

    assert target.support.denominator == 1

    assert target.support.coverage_ratio == 1.0

    assert target.support.evidence_status == "partial"

    assert result.support.evidence_status == "partial"

    assert any(
        "1 admissible intervals have invalid redundant"
        in message
        for message in target.support.limitations
    )


def test_redundant_limitations_remain_activity_local(
    helpers,
):

    ingestion = lifecycle(
        helpers,
        [
            (
                "0001", "Welding", START,
                "W01", "start", "",
            ),
            (
                "0001", "Welding", COMPLETE,
                "W01", "complete", "invalid-timestamp",
            ),
            (
                "0002", "Cutting", START,
                "C01", "start", "",
            ),
            (
                "0002", "Cutting", COMPLETE,
                "C01", "complete", "",
            ),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    targets = inventory(result)

    assert result.support.evidence_status == "partial"

    assert result.support.coverage_ratio == 1.0

    assert targets["Welding"].support.evidence_status == (
        "partial"
    )

    assert targets["Cutting"].support.evidence_status == (
        "available"
    )

    assert targets["Cutting"].statistics.mean_seconds == (
        600
    )

    assert not targets["Cutting"].support.limitations


# =========================================================
# SUPPORT AND POPULATION CONSERVATION
# =========================================================


def test_distinct_cases_are_unioned_across_activities(
    helpers,
):

    ingestion = inline(
        helpers,
        [
            ("0001", "A", COMPLETE, "A01", START, QUEUE),
            ("0001", "B", COMPLETE, "B01", START, QUEUE),
            ("0002", "A", COMPLETE, "A02", START, QUEUE),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    assert result.support.eligible_count == 3

    assert result.support.distinct_case_count == 2

    assert sum(
        item.support.distinct_case_count
        for item in result.activities
    ) == 3


def test_distinct_occurrences_in_same_case_are_retained(
    helpers,
):

    ingestion = inline(
        helpers,
        [
            ("0001", "A", COMPLETE, "A01", START, QUEUE),
            ("0001", "A", COMPLETE, "A02", START, QUEUE),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    target, = result.activities

    assert target.support.eligible_count == 2

    assert target.support.distinct_case_count == 1

    assert target.statistics.count == 2

    assert target.statistics.sum_seconds == 1200

    assert target.statistics.mean_seconds == 600

    assert target.statistics.sample_std_seconds == 0

    assert [
        item.occurrence.source_event_indices
        for item in target.evidence
    ] == [(0,), (1,)]


# =========================================================
# REUSE OF RESOLVED EVIDENCE
# =========================================================


def test_processing_does_not_repeat_occurrence_resolution(
    monkeypatch,
    context,
):

    def unexpected_call(*args, **kwargs):

        pytest.fail(
            "Occurrence resolution was unexpectedly repeated"
        )

    monkeypatch.setattr(
        temporal,
        "resolve_occurrence_evidence",
        unexpected_call,
    )

    result = analyze_processing_duration(context)

    interval, = inventory(result)["Welding"].evidence

    assert interval.occurrence is (
        context.eligible_processing_occurrences[0]
    )


# =========================================================
# INVALID INPUTS
# =========================================================


def test_processing_requires_temporal_context():

    with pytest.raises(
        TypeError,
        match="Expected a prepared TemporalMiningContext",
    ):

        analyze_processing_duration(None)


@pytest.mark.parametrize(
    "metric",
    [
        Capability.FREQUENCY_DFG,
        "processing_duration",
        None,
    ],
)
def test_occurrence_engine_rejects_unsupported_metrics(
    context,
    metric,
):

    with pytest.raises(
        ValueError,
        match="Unsupported occurrence performance metric",
    ):

        analyze_occurrence_performance(
            context,
            metric,
        )


# =========================================================
# PROVENANCE AND REPRODUCIBILITY
# =========================================================


def test_processing_result_round_trip(context):

    first = analyze_processing_duration(context)

    second = analyze_processing_duration(context)

    assert first == second

    serialized = first.model_dump_json()

    restored = (
        OccurrencePerformanceResult.model_validate_json(
            serialized
        )
    )

    assert restored == first

    assert second.model_dump_json() == serialized

    assert restored.model_dump_json() == serialized

    assert "NaN" not in serialized

    assert "Infinity" not in serialized

    with pytest.raises(ValidationError):

        restored.event_count = 999


def test_processing_preserves_assessment_and_provenance(
    context,
):

    mining = context.mining_context

    assessment = mining.assessment_for(
        Capability.PROCESSING_DURATION
    )

    report_before = mining.capability_report.model_dump_json()

    log_before = mining.log.model_dump_json()

    result = analyze_processing_duration(context)

    assert result.support.coverage == assessment.coverage

    assert result.support.evidence_status == (
        assessment.evidence_status
    )

    assert result.support.limitations == (
        assessment.limitations
    )

    assert result.provenance.view == "resolved_occurrence"

    assert result.provenance.algorithm_id == (
        "processing-duration"
    )

    assert result.provenance.algorithm_version == "0.1.0"

    assert result.provenance.canonical_log_sha256 == (
        mining.mapping_context.canonical_log_sha256
    )

    assert result.provenance.mapping_revision_fingerprint == (
        mining.mapping_context.revision_fingerprint
    )

    assert result.provenance.capability_report_ref == (
        mining.capability_report.capability_report_ref
    )

    assert result.provenance.quality_provenance == (
        mining.capability_report.provenance
    )

    assert mining.capability_report.model_dump_json() == (
        report_before
    )

    assert mining.log.model_dump_json() == log_before

    assert assessment.implementation_status == (
        "not_implemented"
    )


# =========================================================
# ADDITIONAL TARGET SUPPORT INVARIANTS
# =========================================================


def test_partial_coverage_within_one_activity(helpers):

    ingestion = inline(
        helpers,
        [
            ("0001", "A", COMPLETE, "A01", START, QUEUE),
            ("0002", "A", COMPLETE, "A02", "", ""),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    target, = result.activities

    assert target.candidate_occurrence_count == 2

    assert target.support.eligible_count == 1

    assert target.support.denominator == 2

    assert target.support.coverage_ratio == 0.5

    assert target.support.evidence_status == "partial"

    assert target.statistics.count == 1

    assert target.statistics.mean_seconds == 600

    assert any(
        "missing interval evidence" in message
        for message in target.support.limitations
    )


def test_eligible_interval_with_unknown_local_denominator(
    helpers,
):

    ingestion = lifecycle(
        helpers,
        [
            ("0001", "A", START, "A01", "start", ""),
            ("0001", "A", COMPLETE, "A01", "complete", ""),
            ("0002", "A", COMPLETE, "", "complete", ""),
        ],
    )

    result = analyze_processing_duration(
        prepare(ingestion)
    )

    target, = result.activities

    assert target.candidate_occurrence_count == 2

    assert target.support.eligible_count == 1

    assert target.support.denominator is None

    assert target.support.coverage_ratio is None

    assert target.support.evidence_status == "partial"

    assert target.statistics.mean_seconds == 600

    assert result.support.denominator is None

    assert any(
        "association is ambiguous" in message
        for message in target.support.limitations
    )


def test_multiple_redundant_references_count_one_interval(
    helpers,
):

    ingestion = lifecycle(
        helpers,
        [
            (
                "0001", "Welding", START,
                "W01", "start", "invalid-start-1",
            ),
            (
                "0001", "Welding", COMPLETE,
                "W01", "complete", "invalid-start-2",
            ),
        ],
    )

    ctx = prepare(ingestion)

    limitations = (
        ctx.temporal_assessment
        .redundant_endpoint_limitations
    )

    assert len(limitations) == 2

    result = analyze_processing_duration(ctx)

    target, = result.activities

    assert target.statistics.count == 1

    assert target.statistics.mean_seconds == 600

    assert target.support.coverage_ratio == 1.0

    assert target.support.evidence_status == "partial"

    messages = [
        message
        for message in target.support.limitations
        if "invalid redundant endpoint evidence" in message
    ]

    assert len(messages) == 1

    assert messages[0].startswith(
        "1 admissible intervals"
    )


# =========================================================
# SIX-ALGORITHM INTEGRATION
# =========================================================


def integrated_processing_result(ingestion):
    """Test-only orchestration of the six implemented analyses."""

    mining, quality = TC["prepare"](ingestion)

    original = quality.capability_report

    algorithms = SPANS[
        "STRUCTURAL_AND_TEMPORAL_ALGORITHMS"
    ]

    implemented = {
        *algorithms,
        Capability.PROCESSING_DURATION,
    }

    payload = original.model_dump(mode="python")

    payload["capability_report_ref"] = (
        "synthetic-processing-execution-report"
    )

    for item in payload["assessments"]:

        if item["capability"] in implemented:

            item["implementation_status"] = (
                "implemented"
            )

    execution = CapabilityReport.model_validate(
        payload
    )

    execution_context = prepare_mining_context(
        ingestion,
        execution,
    )

    temporal_context = prepare_temporal_mining_context(
        execution_context,
        quality,
    )

    outcomes = []

    for capability in Capability:

        assessment = execution_context.assessment_for(
            capability
        )

        if capability == Capability.PROCESSING_DURATION:

            result = analyze_processing_duration(
                temporal_context
            )

        elif capability in algorithms:

            result = algorithms[capability](
                execution_context
            )

        else:

            outcomes.append(
                AnalysisOutcome(
                    assessment=assessment,
                    status="skipped_not_implemented",
                )
            )

            continue

        outcomes.append(
            AnalysisOutcome(
                assessment=assessment,
                status="completed",
                result=result,
            )
        )

    return MiningResult(
        original_capability_report=original,
        execution_capability_report=execution,
        canonical_log_sha256=(
            mining.mapping_context.canonical_log_sha256
        ),
        mapping_revision_fingerprint=(
            mining.mapping_context.revision_fingerprint
        ),
        event_count=len(mining.log.events),
        case_count=len({
            event.case_id
            for event in mining.log.events
        }),
        outcomes=tuple(outcomes),
    )


@pytest.mark.parametrize(
    "profile",
    [
        "completion_only",
        "inline",
        "lifecycle",
    ],
)
def test_real_six_algorithm_integration(
    helpers,
    profile,
):

    if profile == "completion_only":

        ingestion = DFG["ingest_rows"](
            helpers,
            DFG["REFERENCE_ROWS"],
        )

    elif profile == "inline":

        ingestion = TC["inline_ingestion"](helpers)

    else:

        ingestion = TC["lifecycle_ingestion"](helpers)

    result = integrated_processing_result(
        ingestion
    )

    assert not result.has_failures

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 6

    outcome = result.outcome_for(
        Capability.PROCESSING_DURATION
    )

    assert outcome.is_completed

    processing = outcome.result

    assert processing.event_count == result.event_count

    assert processing.case_count == result.case_count

    if profile == "completion_only":

        assert processing.support.eligible_count == 0

        assert processing.support.evidence_status == (
            "unavailable"
        )

        assert all(
            item.statistics is None
            for item in processing.activities
        )

    else:

        target = inventory(processing)["Welding"]

        assert target.statistics.mean_seconds == 600

        assert processing.support.eligible_count == 1

    if profile == "inline":

        # A singleton event-level case can have a zero
        # observed span and a positive inline processing
        # duration. These metrics have different boundaries.

        spans = result.outcome_for(
            Capability.OBSERVED_CASE_SPAN
        ).result

        assert spans.statistics.sum_seconds == 0

        assert inventory(
            processing
        )["Welding"].statistics.mean_seconds == 600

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
