"""End-to-end occurrence queue waiting-time verification."""

import math
import runpy

from pathlib import Path

import pytest

from pydantic import ValidationError

from core.capabilities import temporal

from core.mining.context import prepare_mining_context

from core.mining.processing_duration import (
    analyze_processing_duration,
)

from core.mining.queue_waiting_time import (
    analyze_queue_waiting_time,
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

PD = runpy.run_path(
    str(HERE / "test_processing_duration.py")
)

TC = PD["TC"]
DFG = PD["DFG"]
SPANS = PD["SPANS"]

QUEUE = PD["QUEUE"]
START = PD["START"]
COMPLETE = PD["COMPLETE"]

prepare = PD["prepare"]
inline = PD["inline"]
lifecycle = PD["lifecycle"]
inventory = PD["inventory"]


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


@pytest.fixture
def context(helpers):

    return prepare(
        TC["inline_ingestion"](helpers)
    )


def lifecycle_with_queue(helpers, rows):

    return TC["ingest"](
        helpers,
        rows,
        optional_fields=(
            "activity_instance_id",
            "lifecycle",
            "start_timestamp",
            "queue_entry",
        ),
        semantics="lifecycle",
        correlation_rule="case_activity_instance",
    )


def invalid_redundant_queue_ingestion(helpers):

    return lifecycle_with_queue(
        helpers,
        [
            (
                "0001", "Welding", QUEUE,
                "W01", "queue_entry", "", "",
            ),
            (
                "0001", "Welding", START,
                "W01", "start", "", "",
            ),
            (
                "0001", "Welding", COMPLETE,
                "W01", "complete", "", "invalid-queue",
            ),
        ],
    )


def missing_completion_ingestion(helpers):

    return lifecycle(
        helpers,
        [
            (
                "0001", "Welding", QUEUE,
                "W01", "queue_entry", "",
            ),
            (
                "0001", "Welding", START,
                "W01", "start", "",
            ),
        ],
    )


# =========================================================
# VERIFIED INPUT PROFILES
# =========================================================


def test_completion_only_preserves_unavailable_waiting(
    helpers,
):

    ingestion = DFG["ingest_rows"](
        helpers,
        DFG["REFERENCE_ROWS"],
    )

    result = analyze_queue_waiting_time(
        prepare(ingestion)
    )

    assert result.event_count == 6
    assert result.case_count == 3

    assert result.candidate_occurrence_count == 6

    assert result.support.eligible_count == 0
    assert result.support.denominator == 6

    assert result.support.coverage_ratio == 0.0

    assert result.support.evidence_status == (
        "unavailable"
    )

    targets = inventory(result)

    assert set(targets) == {"A", "B", "C"}

    assert {
        activity: target.candidate_occurrence_count
        for activity, target in targets.items()
    } == {
        "A": 3,
        "B": 2,
        "C": 1,
    }

    for target in targets.values():

        assert target.statistics is None
        assert target.evidence == ()

        assert target.support.eligible_count == 0

        assert target.support.evidence_status == (
            "unavailable"
        )


def test_inline_waiting_distribution(context):

    result = analyze_queue_waiting_time(context)

    assert result.metric == (
        Capability.QUEUE_WAITING_TIME
    )

    assert result.event_count == 2
    assert result.case_count == 2

    assert result.candidate_occurrence_count == 2

    assert result.support.eligible_count == 1
    assert result.support.denominator == 2

    assert result.support.coverage_ratio == 0.5
    assert result.support.distinct_case_count == 1

    assert result.support.evidence_status == "partial"

    targets = inventory(result)

    welding = targets["Welding"]

    assert welding.statistics.count == 1

    assert welding.statistics.mean_seconds == 300

    assert welding.statistics.sample_std_seconds is None

    assert welding.support.evidence_status == "available"

    assert welding.support.coverage_ratio == 1.0

    interval, = welding.evidence

    assert interval.duration_microseconds == 300_000_000

    assert interval.occurrence.source_event_indices == (0,)

    assert targets["Inspection"].statistics is None


def test_inline_and_lifecycle_waiting_equivalence(
    helpers,
    context,
):

    first = inventory(
        analyze_queue_waiting_time(context)
    )["Welding"]

    lifecycle_context = prepare(
        TC["lifecycle_ingestion"](helpers)
    )

    lifecycle_result = analyze_queue_waiting_time(
        lifecycle_context
    )

    second = inventory(lifecycle_result)["Welding"]

    assert first.statistics == second.statistics

    assert first.support == second.support

    assert lifecycle_result.event_count == 3

    assert lifecycle_result.candidate_occurrence_count == 1

    assert lifecycle_result.support.eligible_count == 1

    interval, = second.evidence

    assert interval.occurrence.source_event_indices == (
        0, 1, 2,
    )


def test_uncorrelated_lifecycle_waiting_is_unavailable(
    helpers,
):

    ctx = prepare(
        TC["lifecycle_ingestion"](
            helpers,
            correlated=False,
        )
    )

    result = analyze_queue_waiting_time(ctx)

    assert result.candidate_occurrence_count == 3

    assert result.support.eligible_count == 0

    assert result.support.denominator is None

    assert result.support.coverage_ratio is None

    assert result.support.evidence_status == (
        "unavailable"
    )

    target, = result.activities

    assert target.support.denominator is None

    assert target.statistics is None

    assert target.evidence == ()


# =========================================================
# WAITING-SPECIFIC ELIGIBILITY
# =========================================================


def test_waiting_does_not_require_completion(helpers):

    ctx = prepare(
        missing_completion_ingestion(helpers)
    )

    waiting = analyze_queue_waiting_time(ctx)

    processing = analyze_processing_duration(ctx)

    target, = waiting.activities

    interval, = target.evidence

    assert interval.occurrence.completion.instant is None

    assert interval.duration_microseconds == 300_000_000

    assert target.statistics.mean_seconds == 300

    assert target.support.evidence_status == "available"

    assert waiting.candidate_occurrence_count == 1

    assert waiting.support.eligible_count == 1

    assert processing.support.eligible_count == 0

    assert processing.activities[0].statistics is None


def test_missing_queue_entry_is_not_zero_waiting(helpers):

    ctx = prepare(
        inline(
            helpers,
            [
                (
                    "0001", "Welding", COMPLETE,
                    "W01", START, "",
                ),
            ],
        )
    )

    waiting = analyze_queue_waiting_time(ctx)

    processing = analyze_processing_duration(ctx)

    target, = waiting.activities

    assert target.statistics is None
    assert target.evidence == ()

    assert target.support.eligible_count == 0

    assert target.support.denominator == 1

    assert target.support.coverage_ratio == 0.0

    assert target.support.evidence_status == (
        "unavailable"
    )

    assert processing.activities[0].statistics.mean_seconds == (
        600
    )


def test_missing_start_prevents_both_metrics(helpers):

    ctx = prepare(
        inline(
            helpers,
            [
                (
                    "0001", "Welding", COMPLETE,
                    "W01", "", QUEUE,
                ),
            ],
        )
    )

    waiting = analyze_queue_waiting_time(ctx)

    processing = analyze_processing_duration(ctx)

    assert waiting.support.eligible_count == 0

    assert processing.support.eligible_count == 0

    assert waiting.activities[0].statistics is None

    assert processing.activities[0].statistics is None


def test_contradictory_waiting_is_not_clipped_to_zero(
    helpers,
):

    ctx = prepare(
        inline(
            helpers,
            [
                (
                    "0001", "Welding", COMPLETE,
                    "W01", START, COMPLETE,
                ),
            ],
        )
    )

    waiting = analyze_queue_waiting_time(ctx)

    processing = analyze_processing_duration(ctx)

    target, = waiting.activities

    assert target.statistics is None
    assert target.evidence == ()

    assert target.support.eligible_count == 0

    assert any(
        "contradictory" in message
        for message in target.support.limitations
    )

    assert processing.activities[0].statistics.mean_seconds == (
        600
    )


def test_processing_conflict_does_not_invalidate_waiting(
    helpers,
):

    ctx = prepare(
        inline(
            helpers,
            [
                (
                    "0001", "Welding", QUEUE,
                    "W01", START, QUEUE,
                ),
            ],
        )
    )

    waiting = analyze_queue_waiting_time(ctx)

    processing = analyze_processing_duration(ctx)

    target, = waiting.activities

    interval, = target.evidence

    assert interval.occurrence.processing_status == (
        "contradictory"
    )

    assert target.statistics.mean_seconds == 300

    assert target.support.evidence_status == "available"

    assert processing.activities[0].statistics is None

    assert processing.support.eligible_count == 0


def test_conflicting_queue_endpoints_prevent_only_waiting(
    helpers,
):

    ingestion = lifecycle_with_queue(
        helpers,
        [
            (
                "0001", "Welding", QUEUE,
                "W01", "queue_entry", "", "",
            ),
            (
                "0001", "Welding", START,
                "W01", "start", "", "",
            ),
            (
                "0001", "Welding", COMPLETE,
                "W01", "complete", "", START,
            ),
        ],
    )

    ctx = prepare(ingestion)

    waiting = analyze_queue_waiting_time(ctx)

    processing = analyze_processing_duration(ctx)

    target, = waiting.activities

    assert target.statistics is None

    assert target.support.eligible_count == 0

    assert any(
        "ambiguous" in message
        for message in target.support.limitations
    )

    assert processing.activities[0].statistics.mean_seconds == (
        600
    )


# =========================================================
# INDEPENDENT NUMERICAL ORACLES
# =========================================================


def test_zero_waiting_samples_are_not_missing(helpers):

    ingestion = inline(
        helpers,
        [
            (
                "0001", "A", COMPLETE,
                "A01", START, START,
            ),
            (
                "0002", "A", COMPLETE,
                "A02", START, START,
            ),
            (
                "0003", "A", COMPLETE,
                "A03", START, "2026-10-01T08:04:51Z",
            ),
        ],
    )

    target, = analyze_queue_waiting_time(
        prepare(ingestion)
    ).activities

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


def test_waiting_microsecond_precision(helpers):

    ingestion = inline(
        helpers,
        [
            (
                "0001", "A", COMPLETE,
                "A01",
                "2026-10-01T08:00:00.000004Z",
                "2026-10-01T08:00:00.000001Z",
            ),
        ],
    )

    target, = analyze_queue_waiting_time(
        prepare(ingestion)
    ).activities

    interval, = target.evidence

    assert interval.duration_microseconds == 3

    assert target.statistics.mean_seconds == 0.000003


def test_waiting_full_calendar_range(helpers):

    ingestion = inline(
        helpers,
        [
            (
                "0001", "A",
                "9999-12-31T23:59:59.999999Z",
                "A01",
                "9999-12-31T23:59:59.999999Z",
                "0001-01-01T00:00:00.000000Z",
            ),
        ],
    )

    target, = analyze_queue_waiting_time(
        prepare(ingestion)
    ).activities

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
# SUPPORT AND POPULATION CONSERVATION
# =========================================================


def test_partial_waiting_coverage_within_activity(
    helpers,
):

    ingestion = inline(
        helpers,
        [
            (
                "0001", "A", COMPLETE,
                "A01", START, QUEUE,
            ),
            (
                "0002", "A", COMPLETE,
                "A02", START, "",
            ),
        ],
    )

    result = analyze_queue_waiting_time(
        prepare(ingestion)
    )

    target, = result.activities

    assert target.candidate_occurrence_count == 2

    assert target.support.eligible_count == 1

    assert target.support.denominator == 2

    assert target.support.coverage_ratio == 0.5

    assert target.support.evidence_status == "partial"

    assert target.statistics.mean_seconds == 300

    assert target.statistics.count == 1


def test_waiting_with_unknown_local_denominator(
    helpers,
):

    ingestion = lifecycle(
        helpers,
        [
            (
                "0001", "A", QUEUE,
                "A01", "queue_entry", "",
            ),
            (
                "0001", "A", START,
                "A01", "start", "",
            ),
            (
                "0002", "A", COMPLETE,
                "", "complete", "",
            ),
        ],
    )

    result = analyze_queue_waiting_time(
        prepare(ingestion)
    )

    target, = result.activities

    assert target.candidate_occurrence_count == 2

    assert target.support.eligible_count == 1

    assert target.support.denominator is None

    assert target.support.coverage_ratio is None

    assert target.support.evidence_status == "partial"

    assert target.statistics.mean_seconds == 300

    assert result.support.denominator is None


def test_waiting_distinct_cases_are_unioned(helpers):

    ingestion = inline(
        helpers,
        [
            ("0001", "A", COMPLETE, "A01", START, QUEUE),
            ("0001", "B", COMPLETE, "B01", START, QUEUE),
            ("0002", "A", COMPLETE, "A02", START, QUEUE),
        ],
    )

    result = analyze_queue_waiting_time(
        prepare(ingestion)
    )

    assert result.support.eligible_count == 3

    assert result.support.distinct_case_count == 2

    assert sum(
        item.support.distinct_case_count
        for item in result.activities
    ) == 3


# =========================================================
# REDUNDANT ENDPOINT LIMITATIONS
# =========================================================


def test_invalid_redundant_queue_affects_only_waiting(
    helpers,
):

    ctx = prepare(
        invalid_redundant_queue_ingestion(helpers)
    )

    limitation, = (
        ctx.temporal_assessment
        .redundant_endpoint_limitations
    )

    assert limitation.field.value == "queue_entry"

    assert set(limitation.capabilities) == {
        Capability.QUEUE_WAITING_TIME,
    }

    waiting = analyze_queue_waiting_time(ctx)

    processing = analyze_processing_duration(ctx)

    waiting_target, = waiting.activities

    processing_target, = processing.activities

    assert waiting_target.statistics.mean_seconds == 300

    assert processing_target.statistics.mean_seconds == 600

    assert waiting_target.support.coverage_ratio == 1.0

    assert waiting_target.support.evidence_status == "partial"

    assert waiting.support.evidence_status == "partial"

    assert processing_target.support.evidence_status == (
        "available"
    )

    assert processing.support.evidence_status == "available"

    assert not processing_target.support.limitations


def test_invalid_redundant_start_affects_both_metrics(
    helpers,
):

    ctx = prepare(
        TC["lifecycle_ingestion"](
            helpers,
            invalid_redundant=True,
        )
    )

    waiting = analyze_queue_waiting_time(ctx)

    processing = analyze_processing_duration(ctx)

    assert waiting.activities[0].statistics.mean_seconds == (
        300
    )

    assert processing.activities[0].statistics.mean_seconds == (
        600
    )

    for result in (waiting, processing):

        target, = result.activities

        assert target.support.coverage_ratio == 1.0

        assert target.support.evidence_status == "partial"

        assert any(
            "invalid redundant endpoint evidence"
            in message
            for message in target.support.limitations
        )


def test_redundant_queue_restriction_remains_local(
    helpers,
):

    ingestion = lifecycle_with_queue(
        helpers,
        [
            (
                "0001", "Welding", QUEUE,
                "W01", "queue_entry", "", "",
            ),
            (
                "0001", "Welding", START,
                "W01", "start", "", "",
            ),
            (
                "0001", "Welding", COMPLETE,
                "W01", "complete", "", "invalid-queue",
            ),
            (
                "0002", "Cutting", QUEUE,
                "C01", "queue_entry", "", "",
            ),
            (
                "0002", "Cutting", START,
                "C01", "start", "", "",
            ),
            (
                "0002", "Cutting", COMPLETE,
                "C01", "complete", "", "",
            ),
        ],
    )

    result = analyze_queue_waiting_time(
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

    assert targets["Cutting"].statistics.mean_seconds == 300

    assert not targets["Cutting"].support.limitations


def test_multiple_redundant_queue_references_count_once(
    helpers,
):

    ingestion = lifecycle_with_queue(
        helpers,
        [
            (
                "0001", "Welding", QUEUE,
                "W01", "queue_entry", "", "",
            ),
            (
                "0001", "Welding", START,
                "W01", "start", "", "invalid-queue-1",
            ),
            (
                "0001", "Welding", COMPLETE,
                "W01", "complete", "", "invalid-queue-2",
            ),
        ],
    )

    ctx = prepare(ingestion)

    assert len(
        ctx.temporal_assessment.redundant_endpoint_limitations
    ) == 2

    target, = analyze_queue_waiting_time(
        ctx
    ).activities

    assert target.statistics.count == 1

    assert target.statistics.mean_seconds == 300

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
# EVIDENCE REUSE AND REPRODUCIBILITY
# =========================================================


def test_waiting_reuses_resolved_occurrences(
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

    waiting = analyze_queue_waiting_time(context)

    processing = analyze_processing_duration(context)

    waiting_interval, = inventory(
        waiting
    )["Welding"].evidence

    processing_interval, = inventory(
        processing
    )["Welding"].evidence

    assert waiting_interval.occurrence is (
        processing_interval.occurrence
    )

    assert waiting_interval.occurrence is (
        context.eligible_waiting_occurrences[0]
    )


def test_waiting_requires_temporal_context():

    with pytest.raises(
        TypeError,
        match="Expected a prepared TemporalMiningContext",
    ):

        analyze_queue_waiting_time(None)


def test_waiting_assessment_provenance_and_round_trip(
    context,
):

    mining = context.mining_context

    assessment = mining.assessment_for(
        Capability.QUEUE_WAITING_TIME
    )

    report_before = mining.capability_report.model_dump_json()

    log_before = mining.log.model_dump_json()

    first = analyze_queue_waiting_time(context)

    second = analyze_queue_waiting_time(context)

    assert first.support.coverage == assessment.coverage

    assert first.support.evidence_status == (
        assessment.evidence_status
    )

    assert first.support.limitations == (
        assessment.limitations
    )

    provenance = first.provenance

    assert provenance.view == "resolved_occurrence"

    assert provenance.algorithm_id == "queue-waiting-time"

    assert provenance.algorithm_version == "0.1.0"

    assert provenance.canonical_log_sha256 == (
        mining.mapping_context.canonical_log_sha256
    )

    assert provenance.mapping_revision_fingerprint == (
        mining.mapping_context.revision_fingerprint
    )

    assert provenance.capability_report_ref == (
        mining.capability_report.capability_report_ref
    )

    assert provenance.quality_provenance == (
        mining.capability_report.provenance
    )

    assert first == second

    serialized = first.model_dump_json()

    restored = (
        OccurrencePerformanceResult.model_validate_json(
            serialized
        )
    )

    assert restored == first

    assert restored.model_dump_json() == serialized

    assert second.model_dump_json() == serialized

    assert "NaN" not in serialized
    assert "Infinity" not in serialized

    assert mining.log.model_dump_json() == log_before

    assert (
        mining.capability_report.model_dump_json()
        == report_before
    )

    assert assessment.implementation_status == (
        "not_implemented"
    )

    with pytest.raises(ValidationError):

        restored.event_count = 999


# =========================================================
# SEVEN-ALGORITHM INTEGRATION
# =========================================================


def integrated_waiting_result(ingestion):
    """Test-only orchestration of seven analytical algorithms.

    Production implementation inventory and failure handling
    will be provided by WP-M2-05.11.
    """

    mining, quality = TC["prepare"](ingestion)

    original = quality.capability_report

    structural_algorithms = SPANS[
        "STRUCTURAL_AND_TEMPORAL_ALGORITHMS"
    ]

    temporal_algorithms = {
        Capability.PROCESSING_DURATION:
            analyze_processing_duration,

        Capability.QUEUE_WAITING_TIME:
            analyze_queue_waiting_time,
    }

    implemented = {
        *structural_algorithms,
        *temporal_algorithms,
    }

    payload = original.model_dump(mode="python")

    payload["capability_report_ref"] = (
        "synthetic-waiting-execution-report"
    )

    for assessment in payload["assessments"]:

        if assessment["capability"] in implemented:

            assessment["implementation_status"] = (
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

        if capability in temporal_algorithms:

            result = temporal_algorithms[capability](
                temporal_context
            )

        elif capability in structural_algorithms:

            result = structural_algorithms[capability](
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


def occurrence_inventory(result):

    return {
        interval.occurrence.source_event_indices:
            interval.occurrence

        for activity in result.activities
        for interval in activity.evidence
    }


def activity_populations(result):

    return {
        target.activity: (
            target.candidate_occurrence_count,
            target.support.denominator,
        )
        for target in result.activities
    }


@pytest.mark.parametrize(
    ("profile", "expected_processing", "expected_waiting"),
    [
        ("completion_only", 0, 0),
        ("inline", 1, 1),
        ("lifecycle", 1, 1),
        ("missing_completion", 0, 1),
        ("invalid_redundant_queue", 1, 1),
        ("uncorrelated_lifecycle", 0, 0),
        ("contradictory_processing", 0, 1),
    ],
)
def test_real_seven_algorithm_integration(
    helpers,
    profile,
    expected_processing,
    expected_waiting,
):

    if profile == "completion_only":

        ingestion = DFG["ingest_rows"](
            helpers,
            DFG["REFERENCE_ROWS"],
        )

    elif profile == "inline":

        ingestion = TC["inline_ingestion"](helpers)

    elif profile == "lifecycle":

        ingestion = TC["lifecycle_ingestion"](helpers)

    elif profile == "missing_completion":

        ingestion = missing_completion_ingestion(
            helpers
        )

    elif profile == "invalid_redundant_queue":

        ingestion = invalid_redundant_queue_ingestion(
            helpers
        )

    elif profile == "uncorrelated_lifecycle":

        ingestion = TC["lifecycle_ingestion"](
            helpers,
            correlated=False,
        )

    else:

        ingestion = inline(
            helpers,
            [
                (
                    "0001", "Welding", QUEUE,
                    "W01", START, QUEUE,
                ),
            ],
        )

    result = integrated_waiting_result(
        ingestion
    )

    assert not result.has_failures

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 7

    assert sum(
        item.status == "skipped_not_implemented"
        for item in result.outcomes
    ) == 5

    processing_outcome = result.outcome_for(
        Capability.PROCESSING_DURATION
    )

    waiting_outcome = result.outcome_for(
        Capability.QUEUE_WAITING_TIME
    )

    assert processing_outcome.is_completed

    assert waiting_outcome.is_completed

    processing = processing_outcome.result

    waiting = waiting_outcome.result

    assert processing.support.eligible_count == (
        expected_processing
    )

    assert waiting.support.eligible_count == (
        expected_waiting
    )

    assert processing.candidate_occurrence_count == (
        waiting.candidate_occurrence_count
    )

    assert processing.support.denominator == (
        waiting.support.denominator
    )

    assert activity_populations(processing) == (
        activity_populations(waiting)
    )

    for analytical in (processing, waiting):

        assert analytical.event_count == result.event_count

        assert analytical.case_count == result.case_count

    processing_evidence = occurrence_inventory(
        processing
    )

    waiting_evidence = occurrence_inventory(
        waiting
    )

    shared = (
        processing_evidence.keys()
        & waiting_evidence.keys()
    )

    for indices in shared:

        assert processing_evidence[indices] == (
            waiting_evidence[indices]
        )

    for indices, occurrence in processing_evidence.items():

        if occurrence.waiting_status == "eligible":

            assert indices in waiting_evidence

    for indices, occurrence in waiting_evidence.items():

        if occurrence.processing_status == "eligible":

            assert indices in processing_evidence

    if expected_processing:

        assert inventory(
            processing
        )["Welding"].statistics.mean_seconds == 600

    if expected_waiting:

        assert inventory(
            waiting
        )["Welding"].statistics.mean_seconds == 300

    if profile == "uncorrelated_lifecycle":

        assert processing.support.denominator is None

        assert waiting.support.denominator is None

    if profile == "invalid_redundant_queue":

        assert processing.support.evidence_status == (
            "available"
        )

        assert waiting.support.evidence_status == "partial"

    serialized = result.model_dump_json()

    restored = MiningResult.model_validate_json(
        serialized
    )

    assert restored == result

    assert restored.model_dump_json() == serialized

    assert all(
        assessment.implementation_status == "not_implemented"
        for assessment
        in result.original_capability_report.assessments
    )
