"""Contract tests; not detector execution or source-fidelity tests."""

from fractions import Fraction

import pytest
from pydantic import ValidationError

from core.models.capabilities import EvidenceCoverage
from core.models.detection import ActivityTarget, DetectionPolicy, TransitionTarget
from core.models.detection_assessment import (
    ExactRankingScore,
    TargetAssessment,
    expected_ranking_status,
    quantitative_coverage_class,
    ranking_comparability_class,
)
from core.models.mining import (
    MAX_ELAPSED_MICROSECONDS,
    MetricSupport,
    duration_statistics_from_microseconds,
)


def make_support(n, c, denominator, status, unit="occurrence"):
    return MetricSupport(
        coverage=EvidenceCoverage(unit=unit, eligible_count=n, denominator=denominator),
        distinct_case_count=c,
        evidence_status=status,
        limitations=() if status == "available" else ("Synthetic restriction",),
    )


def assessment_payload(samples=(0, 0, 9_000_000), *, cases=3, denominator=3,
                       status="available", transition=False, policy=None,
                       ranking_status="ranked", rank=1):
    policy = policy or DetectionPolicy()
    n = len(samples)
    return dict(
        evidence_category="L1_delay_hotspot" if transition else "L2_queue_candidate",
        metric="inter_event_gaps" if transition else "queue_waiting_time",
        view="canonical_event" if transition else "resolved_occurrence",
        target=TransitionTarget(source_activity="A", target_activity="B") if transition else ActivityTarget(activity="B"),
        policy=policy,
        support=make_support(n, cases, denominator, status, "adjacent_pair" if transition else "occurrence"),
        statistics=duration_statistics_from_microseconds(samples),
        score=ExactRankingScore(total_duration_microseconds=sum(samples), sample_count=n) if n else None,
        ranking_status=ranking_status,
        rank=rank,
    )


@pytest.mark.parametrize("total,count", [(0,1), (1,3), (9_000_000,3), (MAX_ELAPSED_MICROSECONDS*3,3)])
def test_exact_score(total, count):
    score = ExactRankingScore(total_duration_microseconds=total, sample_count=count)
    assert score.mean_microseconds == Fraction(total,count)
    assert score.mean_seconds == total / (count*1_000_000)
    assert ExactRankingScore.model_validate_json(score.model_dump_json()) == score


@pytest.mark.parametrize("field,value", [("total_duration_microseconds",v) for v in (-1, True, 1.0, "1", None)] + [("sample_count",v) for v in (0,-1,True,1.0,"1",None)])
def test_invalid_exact_score_types(field,value):
    payload = dict(total_duration_microseconds=3,sample_count=3)
    payload[field] = value
    with pytest.raises(ValidationError):
        ExactRankingScore(**payload)


def test_exact_score_population_bound():
    with pytest.raises(ValidationError,match="population bound"):
        ExactRankingScore(total_duration_microseconds=MAX_ELAPSED_MICROSECONDS*3+1,sample_count=3)


def test_exact_ties_with_different_sample_counts():
    a = ExactRankingScore(total_duration_microseconds=9,sample_count=3)
    b = ExactRankingScore(total_duration_microseconds=15,sample_count=5)
    assert a.mean_microseconds == b.mean_microseconds


def test_distinct_exact_means_with_same_float():
    a = ExactRankingScore(total_duration_microseconds=2**55,sample_count=1)
    b = ExactRankingScore(total_duration_microseconds=2**55+1,sample_count=1)
    assert a.mean_seconds == b.mean_seconds
    assert a.mean_microseconds < b.mean_microseconds
    for score in (a,b):
        result = TargetAssessment(**assessment_payload((score.total_duration_microseconds,),cases=1,denominator=1,policy=DetectionPolicy(min_observations=1,min_distinct_cases=1)))
        assert result.score == score


@pytest.mark.parametrize("n,c,denominator,status,quantitative,comparability", [
    (3,3,3,"available","full","full"),
    (3,3,3,"partial","full","restricted"),
    (3,3,5,"partial","partial","restricted"),
    (3,3,None,"partial","unknown","restricted"),
    (0,0,3,"unavailable","partial",None),
    (0,0,0,"unavailable","unknown",None),
    (0,0,None,"unavailable","unknown",None),
])
def test_coverage_classes(n,c,denominator,status,quantitative,comparability):
    support=make_support(n,c,denominator,status)
    assert quantitative_coverage_class(support)==quantitative
    assert ranking_comparability_class(support)==comparability


@pytest.mark.parametrize("samples,cases,denominator,status,ranking_status,rank", [
    ((0,0,9),3,3,"available","ranked",1),
    ((0,0,0),3,3,"available","no_positive_signal",None),
    ((0,),1,1,"available","insufficient_support",None),
    ((9,9,9),1,3,"available","insufficient_support",None),
    ((9,9),2,2,"available","insufficient_support",None),
    ((0,0,9),3,5,"partial","ranked",2),
    ((0,0,9),3,None,"partial","ranked",1),
    ((0,0,9),3,3,"partial","ranked",1),
    ((),0,3,"unavailable","unavailable",None),
    ((),0,None,"unavailable","unavailable",None),
])
def test_activity_assessment_states(samples,cases,denominator,status,ranking_status,rank):
    model=TargetAssessment(**assessment_payload(samples,cases=cases,denominator=denominator,status=status,ranking_status=ranking_status,rank=rank))
    assert model.ranking_status==ranking_status
    assert model.rank==rank
    assert model.isolated_positive_wait == (sum(v>0 for v in samples)==1)
    assert bool(model.detection_limitations)==model.isolated_positive_wait
    assert model.support.limitations==(() if status=="available" else ("Synthetic restriction",))
    assert TargetAssessment.model_validate_json(model.model_dump_json())==model


@pytest.mark.parametrize("status", ["available","partial"])
def test_transition_assessment(status):
    model=TargetAssessment(**assessment_payload(transition=True,status=status))
    assert model.coverage_class=="full"
    assert model.comparability_class==("full" if status=="available" else "restricted")
    assert not model.isolated_positive_wait
    assert model.detection_limitations==()
    assert TargetAssessment.model_validate_json(model.model_dump_json())==model


@pytest.mark.parametrize("samples,cases,thresholds,expected", [
    ((7,),1,(1,1),"ranked"),
    ((7,7,7),2,(3,2),"ranked"),
    ((7,7,7),2,(3,3),"insufficient_support"),
    ((7,7,7),3,(4,1),"insufficient_support"),
    ((0,),1,(1,1),"no_positive_signal"),
])
def test_policy_overrides(samples,cases,thresholds,expected):
    policy=DetectionPolicy(min_observations=thresholds[0],min_distinct_cases=thresholds[1])
    model=TargetAssessment(**assessment_payload(samples,cases=cases,denominator=len(samples),policy=policy,ranking_status=expected,rank=1 if expected=="ranked" else None))
    assert model.policy==policy


@pytest.mark.parametrize("field,value", [
    ("evidence_category","L1_delay_hotspot"),
    ("evidence_category","L3_capacity_hypothesis"),
    ("metric","processing_duration"),
    ("view","canonical_event"),
    ("target",TransitionTarget(source_activity="A",target_activity="B")),
    ("support",make_support(3,3,3,"available","adjacent_pair")),
    ("ranking_status","unavailable"),
    ("ranking_status","no_positive_signal"),
    ("ranking_status","insufficient_support"),
    ("rank",None), ("rank",0), ("rank",True), ("rank",1.0), ("rank","1"),
    ("score",None),
    ("score",ExactRankingScore(total_duration_microseconds=9_000_000,sample_count=4)),
    ("score",ExactRankingScore(total_duration_microseconds=9_000_001,sample_count=3)),
    ("statistics",None),
    ("statistics",duration_statistics_from_microseconds((9_000_000,))),
    ("policy",DetectionPolicy(min_observations=4)),
])
def test_invalid_assessment(field,value):
    payload=assessment_payload()
    payload[field]=value
    with pytest.raises(ValidationError):
        TargetAssessment(**payload)


@pytest.mark.parametrize("samples,cases,denominator,status,ranking_status", [
    ((),0,0,"unavailable","unavailable"),
    ((7,),1,2,"partial","insufficient_support"),
    ((7,),1,None,"partial","insufficient_support"),
])
def test_reject_invented_or_incomplete_transition_population(samples,cases,denominator,status,ranking_status):
    with pytest.raises(ValidationError,match="nonempty observed gap population"):
        TargetAssessment(**assessment_payload(samples,cases=cases,denominator=denominator,status=status,transition=True,ranking_status=ranking_status,rank=None))


@pytest.mark.parametrize("field,value", [
    ("score",ExactRankingScore(total_duration_microseconds=0,sample_count=1)),
    ("statistics",duration_statistics_from_microseconds((0,))),
    ("rank",1),
])
def test_empty_waiting_rejects_fabricated_values(field,value):
    payload=assessment_payload((),cases=0,denominator=3,status="unavailable",ranking_status="unavailable",rank=None)
    payload[field]=value
    with pytest.raises(ValidationError):
        TargetAssessment(**payload)


def test_zero_signal_cannot_have_rank():
    with pytest.raises(ValidationError,match="Rank must be present exactly"):
        TargetAssessment(**assessment_payload((0,0,0),ranking_status="no_positive_signal",rank=1))


def test_exact_total_consistent_with_positive_count():
    # Construct a locally plausible float summary of 3 positive samples whose
    # total is only 2 microseconds; impossible at the canonical resolution.
    stats=duration_statistics_from_microseconds((0,1,1)).model_dump()
    stats.update(positive_count=3,zero_count=0,min_seconds=0.0000001)
    payload=assessment_payload((0,1,1))
    payload["statistics"]=stats
    with pytest.raises(ValidationError,match="positive sample count"):
        TargetAssessment(**payload)


def test_exact_score_mean_and_sum_are_checked_separately():
    # Inherited statistics tolerate a very small relative discrepancy. The
    # detector must match the exact conversion produced by the mining code.
    payload=assessment_payload((2**55,2**55,2**55))
    stats=payload["statistics"].model_dump()
    stats["sum_seconds"] += 0.0001
    payload["statistics"]=stats
    with pytest.raises(ValidationError,match="Display statistics"):
        TargetAssessment(**payload)


def test_models_frozen():
    model=TargetAssessment(**assessment_payload())
    with pytest.raises(ValidationError):
        model.rank=2
    with pytest.raises(ValidationError):
        model.score.sample_count=4


def test_helper_rejects_incompatible_score():
    support=make_support(3,3,3,"available")
    with pytest.raises(ValueError,match="nonempty evidence count"):
        expected_ranking_status(support,None,DetectionPolicy())
