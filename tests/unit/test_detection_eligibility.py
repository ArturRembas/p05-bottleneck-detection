"""WP-M2-06.5: eligibility projection from existing analytical evidence."""

from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
import runpy

import pytest
from pydantic import ValidationError

from core.detection.eligibility import prepare_target
from core.models.capabilities import Capability, EvidenceCoverage
from core.models.detection import DetectionPolicy
from core.models.detection_assessment import TargetAssessment
from core.models.mining import (
    ActivityPerformance,
    AdjacentGapEvidence,
    MetricSupport,
    OccurrenceIntervalEvidence,
    TransitionPerformance,
    duration_statistics_from_microseconds,
)
from core.models.occurrence import EndpointEvidence, EndpointObservation, OccurrenceEvidence


def support(samples, cases, denominator, status, unit):
    return MetricSupport(
        coverage=EvidenceCoverage(
            unit=unit, eligible_count=len(samples), denominator=denominator,
        ),
        distinct_case_count=cases,
        evidence_status=status,
        limitations=() if status == "available" else ("Synthetic restriction",),
    )


def distribution(samples, cases, denominator, status, kind):
    """Build local synthetic distributions, with actual temporal endpoints."""
    start = datetime(2000, 1, 1, tzinfo=timezone.utc)
    evidence = []
    for i, duration in enumerate(samples):
        case_id = f"case-{i % cases}"
        end = start + timedelta(microseconds=duration)
        if kind == "transition":
            evidence.append(AdjacentGapEvidence(
                case_id=case_id, source_activity=" A ", target_activity="B",
                source_event_index=2*i, target_event_index=2*i+1,
                source_timestamp=start, target_timestamp=end,
            ))
        else:
            occurrence = OccurrenceEvidence(
                case_id=case_id, activity="B", source_event_indices=(i,),
                queue_entry=EndpointEvidence(status="resolved", observations=(
                    EndpointObservation(source_event_index=i, field="queue_entry", timestamp=start),
                )),
                start=EndpointEvidence(status="resolved", observations=(
                    EndpointObservation(source_event_index=i, field="start_timestamp", timestamp=end),
                )),
                completion=EndpointEvidence(status="resolved", observations=(
                    EndpointObservation(source_event_index=i, field="timestamp", timestamp=end),
                )),
            )
            evidence.append(OccurrenceIntervalEvidence(
                metric="queue_waiting_time", occurrence=occurrence,
            ))
    statistics = duration_statistics_from_microseconds(samples)
    if kind == "transition":
        return TransitionPerformance(
            source_activity=" A ", target_activity="B",
            evidence=tuple(evidence), statistics=statistics,
            support=support(samples, cases, denominator, status, "adjacent_pair"),
        )
    return ActivityPerformance(
        activity="B", metric="queue_waiting_time",
        candidate_occurrence_count=denominator if denominator is not None else max(1,len(samples)),
        evidence=tuple(evidence), statistics=statistics,
        support=support(samples, cases, denominator, status, "occurrence"),
    )


def assert_projection(source, prepared, policy):
    """Independent arithmetic and state oracle using source endpoints."""
    is_gap = isinstance(source, TransitionPerformance)
    samples = []
    cases = set()
    for item in source.evidence:
        if is_gap:
            delta = item.target_timestamp - item.source_timestamp
            cases.add(item.case_id)
        else:
            delta = item.occurrence.start.instant - item.occurrence.queue_entry.instant
            cases.add(item.occurrence.case_id)
        samples.append(delta.days*86_400_000_000 + delta.seconds*1_000_000 + delta.microseconds)
    n = len(samples)
    total = sum(samples)
    if n == 0:
        expected = "unavailable"
    elif n < policy.min_observations or len(cases) < policy.min_distinct_cases:
        expected = "insufficient_support"
    elif total == 0:
        expected = "no_positive_signal"
    else:
        expected = "ranked"
    assert prepared.target.identity == (source.transition if is_gap else (source.activity,))
    assert prepared.metric == ("inter_event_gaps" if is_gap else "queue_waiting_time")
    assert prepared.view == ("canonical_event" if is_gap else "resolved_occurrence")
    assert prepared.evidence_category == ("L1_delay_hotspot" if is_gap else "L2_queue_candidate")
    assert prepared.policy == policy
    assert prepared.support == source.support
    assert prepared.statistics == source.statistics
    assert prepared.support.eligible_count == n
    assert prepared.support.distinct_case_count == len(cases)
    assert prepared.ranking_status == expected
    assert prepared.coverage_class == (
        "unknown" if source.support.denominator in (0,None)
        else "full" if n == source.support.denominator else "partial"
    )
    assert prepared.comparability_class == {
        "available": "full", "partial": "restricted", "unavailable": None,
    }[source.support.evidence_status.value]
    if n:
        assert prepared.score.total_duration_microseconds == total
        assert prepared.score.sample_count == n
        assert prepared.score.mean_microseconds == Fraction(total,n)
    else:
        assert prepared.score is None
        assert prepared.statistics is None
    # This is a local contract test, not the global ranking algorithm.
    result = prepared.finalize(rank=1 if expected == "ranked" else None)
    assert result.ranking_status == expected
    assert result.support == source.support
    assert result.score == prepared.score
    assert TargetAssessment.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("kind", ["transition", "waiting"])
@pytest.mark.parametrize("samples,cases,status", [
    ((0,0,9),3,"available"),
    ((0,0,0),3,"available"),
    ((1,),1,"available"),
    ((9,9,9),1,"available"),
    ((0,0,1),3,"partial"),
    ((2**55,2**55+1,2**55),3,"available"),
])
def test_local_projections(kind,samples,cases,status):
    source = distribution(samples,cases,len(samples),status,kind)
    before = source.model_dump_json()
    policy = DetectionPolicy()
    prepared = prepare_target(source,policy)
    assert_projection(source,prepared,policy)
    assert source.model_dump_json() == before


@pytest.mark.parametrize("samples,cases,denominator,status", [
    ((0,0,9),3,5,"partial"),
    ((0,0,9),3,None,"partial"),
    ((),0,3,"unavailable"),
    ((),0,None,"unavailable"),
])
def test_waiting_missingness(samples,cases,denominator,status):
    source = distribution(samples,cases,denominator,status,"waiting")
    policy = DetectionPolicy()
    assert_projection(source,prepare_target(source,policy),policy)


@pytest.mark.parametrize("thresholds", [(1,1),(3,2),(2,4),(5,1)])
def test_policy_is_independent_of_source(thresholds):
    source = distribution((0,1,1),2,3,"available","waiting")
    before = source.model_dump_json()
    policy = DetectionPolicy(min_observations=thresholds[0],min_distinct_cases=thresholds[1])
    assert_projection(source,prepare_target(source,policy),policy)
    assert source.model_dump_json() == before


def test_rank_not_assigned_during_preparation():
    source = distribution((1,2,3),3,3,"available","waiting")
    prepared = prepare_target(source,DetectionPolicy())
    assert not hasattr(prepared,"rank")
    with pytest.raises(FrozenInstanceError):
        prepared.score = None
    with pytest.raises(ValidationError,match="Rank must be present exactly"):
        prepared.finalize()
    assert prepared.finalize(rank=2).rank == 2


def test_unranked_cannot_receive_rank():
    source = distribution((0,0,0),3,3,"available","transition")
    prepared = prepare_target(source,DetectionPolicy())
    with pytest.raises(ValidationError,match="Rank must be present exactly"):
        prepared.finalize(rank=1)


@pytest.mark.parametrize("invalid", [None,{},[],1])
def test_invalid_distribution(invalid):
    with pytest.raises(TypeError,match="TransitionPerformance or ActivityPerformance"):
        prepare_target(invalid,DetectionPolicy())


def test_invalid_policy():
    source = distribution((1,),1,1,"available","transition")
    with pytest.raises(TypeError,match="DetectionPolicy"):
        prepare_target(source,{})


def test_processing_is_not_waiting():
    waiting = distribution((1,),1,1,"available","waiting")
    processing = ActivityPerformance(
        activity=waiting.activity, metric="processing_duration",
        candidate_occurrence_count=1,
        support=waiting.support,
        evidence=tuple(OccurrenceIntervalEvidence(
            metric="processing_duration", occurrence=item.occurrence,
        ) for item in waiting.evidence),
        statistics=duration_statistics_from_microseconds((0,)),
    )
    with pytest.raises(ValueError,match="Only queue waiting"):
        prepare_target(processing,DetectionPolicy())


@pytest.fixture(scope="module")
def mining_profiles():
    from core.services.mining_service import run_mining
    module = runpy.run_path(str(
        Path(__file__).resolve().parents[1] / "integration" / "test_mining_service.py"
    ))
    helpers = module["helpers"].__wrapped__()

    def run(profile):
        return run_mining(
            module["profile_ingestion"](helpers,profile),
            capability_report_ref="eligibility-original",
            execution_capability_report_ref="eligibility-execution",
        ).mining_result

    return run


@pytest.mark.parametrize("profile", [
    "completion_only","singletons","inline","lifecycle",
    "uncorrelated","missing_completion","invalid_redundant_queue","missing_resource_role",
])
def test_real_mining_profiles(mining_profiles,profile):
    result = mining_profiles(profile)
    before = result.model_dump_json()
    policy = DetectionPolicy()
    gaps = result.outcome_for(Capability.INTER_EVENT_GAPS)
    waits = result.outcome_for(Capability.QUEUE_WAITING_TIME)
    assert gaps.is_completed and waits.is_completed
    for source in (*gaps.result.transitions,*waits.result.activities):
        assert_projection(source,prepare_target(source,policy),policy)
    assert result.model_dump_json() == before
