"""WP-M2-06.7: L2 waiting detection and independent numerical oracle."""
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
import runpy

import pytest

from core.detection.l2 import detect_l2
from core.models.capabilities import Capability, EvidenceCoverage
from core.models.detection import DetectionPolicy
from core.models.detection_assessment import TargetAssessment
from core.models.mining import (
    ActivityPerformance, MetricSupport, OccurrenceIntervalEvidence,
    OccurrencePerformanceResult, duration_statistics_from_microseconds,
)
from core.models.occurrence import EndpointEvidence, EndpointObservation, OccurrenceEvidence


@pytest.fixture(scope="module")
def mining_profiles():
    from core.services.mining_service import run_mining
    module = runpy.run_path(str(
        Path(__file__).resolve().parents[1] / "integration" / "test_mining_service.py"
    ))
    helpers = module["helpers"].__wrapped__()

    def run(profile):
        return run_mining(
            module["profile_ingestion"](helpers, profile),
            capability_report_ref="l2-original",
            execution_capability_report_ref="l2-execution",
        ).mining_result
    return run


@pytest.fixture(scope="module")
def waiting_provenance(mining_profiles):
    # Reuse a valid provenance shape for synthetic contract fixtures;
    # this is not an artifact identity for the synthetic population.
    return mining_profiles("inline").outcome_for(Capability.QUEUE_WAITING_TIME).result.provenance


def metric_support(n, c, denominator, status):
    return MetricSupport(
        coverage=EvidenceCoverage(unit="occurrence", eligible_count=n,
                                  denominator=denominator),
        distinct_case_count=c,
        evidence_status=status,
        limitations=() if status == "available" else ("Synthetic restriction",),
    )


def synthetic_result(provenance, rows, *, processing=False, processing_us=0):
    """Rows: label, wait samples (us), distinct cases, candidates, N, status.

    One event per occurrence, disjoint case namespaces between activities.
    Ineligible candidate groups are retained in the population count.
    """
    metric = "processing_duration" if processing else "queue_waiting_time"
    activities = []
    offset = 0
    start = datetime(2000, 1, 1, tzinfo=timezone.utc)
    for label, samples, cases, candidates, denominator, status in rows:
        evidence = []
        for i, wait in enumerate(samples):
            index = offset+i
            service_start = start+timedelta(microseconds=wait)
            completion = service_start+timedelta(microseconds=processing_us)

            def endpoint(field, timestamp):
                return EndpointEvidence(status="resolved", observations=(
                    EndpointObservation(source_event_index=index, field=field,
                                        timestamp=timestamp),
                ))

            evidence.append(OccurrenceIntervalEvidence(
                metric=metric,
                occurrence=OccurrenceEvidence(
                    case_id=f"{offset}:{i % cases}", activity=label,
                    source_event_indices=(index,),
                    queue_entry=endpoint("queue_entry", start),
                    start=endpoint("start_timestamp", service_start),
                    completion=endpoint("timestamp", completion),
                ),
            ))
        values = (processing_us,)*len(samples) if processing else samples
        activities.append(ActivityPerformance(
            activity=label, metric=metric, candidate_occurrence_count=candidates,
            support=metric_support(len(samples), cases, denominator, status),
            statistics=duration_statistics_from_microseconds(values),
            evidence=tuple(evidence),
        ))
        offset += candidates
    n = sum(a.support.eligible_count for a in activities)
    c = sum(a.support.distinct_case_count for a in activities)
    denominator = None if any(a.support.denominator is None for a in activities) else offset
    status = ("unavailable" if not n else "available"
              if all(a.support.evidence_status == "available" for a in activities)
              else "partial")
    return OccurrencePerformanceResult(
        provenance=provenance, metric=metric, event_count=offset,
        case_count=c+offset-n, candidate_occurrence_count=offset,
        support=metric_support(n,c,denominator,status),
        activities=tuple(activities),
    )


def assert_oracle(waiting, assessments, policy):
    expected = {}
    for source in waiting.activities:
        samples = []
        cases = set()
        for item in source.evidence:
            delta = item.occurrence.start.instant - item.occurrence.queue_entry.instant
            samples.append(delta.days*86_400_000_000 + delta.seconds*1_000_000 + delta.microseconds)
            cases.add(item.occurrence.case_id)
        n = len(samples)
        total = sum(samples)
        status = ("unavailable" if not n else "insufficient_support"
                  if n < policy.min_observations or len(cases) < policy.min_distinct_cases
                  else "no_positive_signal" if total == 0 else "ranked")
        group = {"available":"full", "partial":"restricted", "unavailable":None}[source.support.evidence_status.value]
        expected[(source.activity,)] = (source, Fraction(total,n) if n else None,
                                       total, status, group, cases, samples)
    assert [a.target.identity for a in assessments] == sorted(expected)
    for a in assessments:
        source, mean, total, status, group, cases, samples = expected[a.target.identity]
        assert a.policy == policy
        assert a.evidence_category == "L2_queue_candidate"
        assert a.metric == "queue_waiting_time"
        assert a.view == "resolved_occurrence"
        assert a.support == source.support
        assert a.statistics == source.statistics
        assert a.support.distinct_case_count == len(cases)
        assert a.support.eligible_count == len(samples)
        assert a.coverage_class == ("unknown" if source.support.denominator is None
                                    else "full" if len(samples) == source.support.denominator
                                    else "partial")
        assert a.comparability_class == group
        assert a.ranking_status == status
        assert a.isolated_positive_wait == (sum(x>0 for x in samples)==1)
        if samples:
            assert a.score.sample_count == len(samples)
            assert a.score.total_duration_microseconds == total
            assert a.score.mean_microseconds == mean
        else:
            assert a.score is None and a.statistics is None
        if status == "ranked":
            # Independent of the production sorting/dense-rank loop.
            higher = {m for _,m,_,s,g,_,_ in expected.values()
                      if s == "ranked" and g == group and m > mean}
            assert a.rank == 1+len(higher)
        else:
            assert a.rank is None
        assert TargetAssessment.model_validate_json(a.model_dump_json()) == a


def full(label,samples,cases=None):
    n=len(samples)
    return (label,samples,n if cases is None else cases,n,n,"available")


@pytest.mark.parametrize("samples,expected_mean,expected_status", [
    ((0,)+(1_200_000_000,)*7,1050,"ranked"),  # DV-02
    ((0,)*8,0,"no_positive_signal"),         # DV-03
    ((1_650_000_000,)*12,1650,"ranked"),      # DV-04
    ((0,)*7+(1_620_000_000,),202.5,"ranked"), # DV-06 transient illustration
    ((0,0,9_000_000),3,"ranked"),            # DV-13
])
def test_numeric_waiting_oracles(waiting_provenance,samples,expected_mean,expected_status):
    waiting=synthetic_result(waiting_provenance,[full("CNC",samples)])
    policy=DetectionPolicy()
    result=detect_l2(waiting,policy)
    assert result[0].statistics.mean_seconds == expected_mean
    assert result[0].ranking_status == expected_status
    if sum(x>0 for x in samples)==1:
        assert result[0].isolated_positive_wait
        assert any("persistent congestion" in note for note in result[0].detection_limitations)
    assert_oracle(waiting,result,policy)


def test_processing_high_waiting_zero(waiting_provenance):
    rows=[full("CNC",(0,)*12)]
    waiting=synthetic_result(waiting_provenance,rows,processing_us=1_200_000_000)
    processing=synthetic_result(waiting_provenance,rows,processing=True,processing_us=1_200_000_000)
    assert processing.activities[0].statistics.mean_seconds == 1200
    assert detect_l2(waiting,DetectionPolicy())[0].ranking_status == "no_positive_signal"
    with pytest.raises(ValueError,match="queue waiting"):
        detect_l2(processing,DetectionPolicy())


@pytest.mark.parametrize("thresholds",[(3,3),(1,1),(3,1),(2,5)])
def test_mixed_inventory_and_policy(waiting_provenance,thresholds):
    rows=[full("A",(3,9,15)),full("B",(9,)*5),full("C",(0,)*3),
          full("D",(100,)*3,1),full("E",(0,)),
          ("F",(90,)*3,3,5,5,"partial"),
          ("G",(80,)*3,3,3,None,"partial"),
          ("H",(70,)*3,3,3,3,"partial"),
          ("I",(),0,3,3,"unavailable"),
          ("J",(),0,2,None,"unavailable")]
    waiting=synthetic_result(waiting_provenance,rows)
    policy=DetectionPolicy(min_observations=thresholds[0],min_distinct_cases=thresholds[1])
    before=waiting.model_dump_json()
    result=detect_l2(waiting,policy)
    assert_oracle(waiting,result,policy)
    reverse=OccurrencePerformanceResult.model_validate({
        **waiting.model_dump(mode="python"),"activities":tuple(reversed(waiting.activities)),
    })
    assert detect_l2(reverse,policy)==result
    assert waiting.model_dump_json()==before
    if thresholds==(3,3):
        assert [(a.target.identity,a.rank) for a in result if a.rank is not None]==[
            (("A",),1),(("B",),1),(("F",),1),(("G",),2),(("H",),3),
        ]


def test_all_unavailable(waiting_provenance):
    waiting=synthetic_result(waiting_provenance,[
        ("A",(),0,3,3,"unavailable"),("B",(),0,2,None,"unavailable"),
    ])
    result=detect_l2(waiting,DetectionPolicy())
    assert len(result)==2
    assert all(a.ranking_status=="unavailable" for a in result)
    assert_oracle(waiting,result,DetectionPolicy())


def test_exact_float_collision(waiting_provenance):
    low=2**55
    waiting=synthetic_result(waiting_provenance,[
        full(" A ",(low,)*3),full("Z",(low+1,)*3),
    ])
    result=detect_l2(waiting,DetectionPolicy())
    assert result[0].statistics.mean_seconds==result[1].statistics.mean_seconds
    assert [a.rank for a in result]==[2,1]
    assert_oracle(waiting,result,DetectionPolicy())


@pytest.mark.parametrize("invalid",[None,{},[],1])
def test_invalid_input(invalid):
    with pytest.raises(TypeError,match="OccurrencePerformanceResult"):
        detect_l2(invalid,DetectionPolicy())


def test_invalid_policy(waiting_provenance):
    waiting=synthetic_result(waiting_provenance,[("A",(),0,3,3,"unavailable")])
    with pytest.raises(TypeError,match="DetectionPolicy"):
        detect_l2(waiting,{})


@pytest.mark.parametrize("profile",["completion_only","singletons","inline","lifecycle",
                                    "uncorrelated","missing_completion","invalid_redundant_queue","missing_resource_role"])
def test_real_mining_l2(mining_profiles,profile):
    result=mining_profiles(profile)
    before=result.model_dump_json()
    waiting=result.outcome_for(Capability.QUEUE_WAITING_TIME)
    processing=result.outcome_for(Capability.PROCESSING_DURATION)
    assert waiting.is_completed and processing.is_completed
    for policy in (DetectionPolicy(),DetectionPolicy(min_observations=1,min_distinct_cases=1)):
        assessments=detect_l2(waiting.result,policy)
        assert_oracle(waiting.result,assessments,policy)
        if profile in ("completion_only","singletons","uncorrelated"):
            assert all(a.ranking_status=="unavailable" for a in assessments)
    with pytest.raises(ValueError,match="queue waiting"):
        detect_l2(processing.result,DetectionPolicy())
    assert result.model_dump_json()==before
