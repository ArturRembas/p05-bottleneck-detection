"""WP-M2-06.6: supported L1 detection, independent exact-rank oracle."""
from fractions import Fraction
from pathlib import Path
import runpy

import pytest

from core.detection.eligibility import prepare_target
from core.detection.l1 import detect_l1
from core.detection.reference import build_reference_comparator
from core.detection.supported_ranking import rank_prepared_targets
from core.models.detection import DetectionPolicy
from core.models.detection_assessment import TargetAssessment
from core.models.mining import InterEventGapsResult

# Reuse the previously verified synthetic distribution and service fixtures.
REF = runpy.run_path(str(Path(__file__).with_name("test_reference_comparator.py")))
mining_helpers = REF["mining_helpers"]
gap_provenance = REF["gap_provenance"]
synthetic_gaps = REF["synthetic_gaps"]


def assert_oracle(gaps, assessments, policy):
    expected = {}
    for source in gaps.transitions:
        samples = []
        cases = set()
        for item in source.evidence:
            delta = item.target_timestamp - item.source_timestamp
            samples.append(delta.days*86_400_000_000 + delta.seconds*1_000_000 + delta.microseconds)
            cases.add(item.case_id)
        n = len(samples)
        total = sum(samples)
        status = (
            "insufficient_support" if n < policy.min_observations or len(cases) < policy.min_distinct_cases
            else "no_positive_signal" if total == 0 else "ranked"
        )
        group = "full" if source.support.evidence_status == "available" else "restricted"
        expected[source.transition] = (source, Fraction(total,n), total, status, group, len(cases))
    assert [a.target.identity for a in assessments] == sorted(expected)
    for a in assessments:
        source, mean, total, status, group, cases = expected[a.target.identity]
        assert a.policy == policy
        assert a.evidence_category == "L1_delay_hotspot"
        assert a.metric == "inter_event_gaps"
        assert a.view == "canonical_event"
        assert a.support == source.support
        assert a.statistics == source.statistics
        assert a.score.sample_count == len(source.evidence)
        assert a.score.total_duration_microseconds == total
        assert a.score.mean_microseconds == mean
        assert a.support.distinct_case_count == cases
        assert a.coverage_class == "full"
        assert a.comparability_class == group
        assert a.ranking_status == status
        # Count distinct strictly greater means inside the group, independent
        # of the production sorting and dense-rank loop.
        higher = {m for _,m,_,s,g,_ in expected.values()
                  if s == "ranked" and g == group and m > mean}
        assert a.rank == (1+len(higher) if status == "ranked" else None)


def test_dv01_supported_reference_difference(gap_provenance):
    gaps = synthetic_gaps(gap_provenance, [
        ("Fresatura","Fresatura",(2_520_000_000,)),
        ("Fresatura","Saldatura",(2_130_000_000,)*4),
    ])
    policy = DetectionPolicy()
    result = detect_l1(gaps,policy)
    assert [(a.target.identity,a.ranking_status,a.rank) for a in result] == [
        (("Fresatura","Fresatura"),"insufficient_support",None),
        (("Fresatura","Saldatura"),"ranked",1),
    ]
    assert [e.target.identity for e in build_reference_comparator(gaps).entries] == [
        ("Fresatura","Fresatura"),("Fresatura","Saldatura"),
    ]
    assert_oracle(gaps,result,policy)


@pytest.mark.parametrize("partial", [False, True])
@pytest.mark.parametrize("thresholds", [(3,3),(1,1),(4,2),(2,5)])
def test_supported_ranking_policy_and_ties(gap_provenance,partial,thresholds):
    gaps = synthetic_gaps(gap_provenance, [
        ("D","E",(0,0,0)),("C","D",(9,)*5),("B","C",(3,9,15)),
        ("A","B",(20,)),("E","F",(0,0,1)),("Z","Z",(0,)),
    ],partial=partial)
    policy = DetectionPolicy(min_observations=thresholds[0],min_distinct_cases=thresholds[1])
    before = gaps.model_dump_json()
    result = detect_l1(gaps,policy)
    assert_oracle(gaps,result,policy)
    reversed_gaps = InterEventGapsResult.model_validate({
        **gaps.model_dump(mode="python"),"transitions":tuple(reversed(gaps.transitions)),
    })
    assert detect_l1(reversed_gaps,policy) == result
    assert gaps.model_dump_json() == before
    for a in result:
        assert TargetAssessment.model_validate_json(a.model_dump_json()) == a


def test_exact_float_collision(gap_provenance):
    low = 2**55
    gaps = synthetic_gaps(gap_provenance, [
        ("A","B",(low,)*3),("Z","B",(low+1,)*3),
    ])
    result = detect_l1(gaps,DetectionPolicy())
    assert result[0].statistics.mean_seconds == result[1].statistics.mean_seconds
    assert [a.rank for a in result] == [2,1]
    assert_oracle(gaps,result,DetectionPolicy())


def test_fractional_means_and_exact_ties(gap_provenance):
    gaps = synthetic_gaps(gap_provenance, [
        ("A","B",(0,1,1)),("B","C",(0,0,1)),
        ("C","D",(0,0,1,0,1,0)),("D","E",(0,1,1,1)),
    ])
    result = detect_l1(gaps,DetectionPolicy())
    assert [a.rank for a in result] == [2,3,3,1]
    assert_oracle(gaps,result,DetectionPolicy())


def test_empty_and_zero_only(gap_provenance):
    policy = DetectionPolicy()
    assert detect_l1(synthetic_gaps(gap_provenance,[]),policy) == ()
    gaps = synthetic_gaps(gap_provenance,[("A","B",(0,)*3)])
    result = detect_l1(gaps,policy)
    assert result[0].ranking_status == "no_positive_signal"
    assert result[0].rank is None
    assert_oracle(gaps,result,policy)


def test_separate_comparability_groups(gap_provenance):
    # Exercise the shared ranking boundary with valid local distributions.
    # Real gap mining conservatively propagates log-level restrictions.
    full = synthetic_gaps(gap_provenance, [
        ("A","B",(9,)*3),("B","C",(3,)*3),
    ])
    restricted = synthetic_gaps(gap_provenance, [
        ("C","D",(50,)*3),("D","E",(20,)*3),
    ],partial=True)
    policy = DetectionPolicy()
    prepared = tuple(prepare_target(t,policy) for t in (*full.transitions,*restricted.transitions))
    result = rank_prepared_targets(prepared)
    assert [(a.comparability_class,a.rank) for a in result] == [
        ("full",1),("full",2),("restricted",1),("restricted",2),
    ]


def test_repeated_case_support(gap_provenance):
    from datetime import datetime, timedelta, timezone
    from core.models.mining import AdjacentGapEvidence, TransitionPerformance, MetricSupport, duration_statistics_from_microseconds
    from core.models.capabilities import EvidenceCoverage
    start = datetime(2000,1,1,tzinfo=timezone.utc)
    evidence = tuple(AdjacentGapEvidence(
        case_id="same-case",source_activity="A",target_activity="A",
        source_event_index=i,target_event_index=i+1,
        source_timestamp=start+timedelta(seconds=i),
        target_timestamp=start+timedelta(seconds=i+1),
    ) for i in range(3))
    support = MetricSupport(coverage=EvidenceCoverage(unit="adjacent_pair",eligible_count=3,denominator=3),
                            distinct_case_count=1,evidence_status="available")
    distribution = TransitionPerformance(source_activity="A",target_activity="A",evidence=evidence,
                                         statistics=duration_statistics_from_microseconds((1_000_000,)*3),support=support)
    gaps = InterEventGapsResult(provenance=gap_provenance,support=support,event_count=4,case_count=1,
                                transitions=(distribution,))
    default = detect_l1(gaps,DetectionPolicy())
    assert default[0].ranking_status == "insufficient_support"
    override = DetectionPolicy(min_distinct_cases=1)
    assert detect_l1(gaps,override)[0].rank == 1
    assert_oracle(gaps,default,DetectionPolicy())
    assert_oracle(gaps,detect_l1(gaps,override),override)


@pytest.mark.parametrize("invalid", [None,{},[],1])
def test_invalid_input(invalid):
    with pytest.raises(TypeError,match="InterEventGapsResult"):
        detect_l1(invalid,DetectionPolicy())


def test_invalid_policy_even_for_empty_result(gap_provenance):
    with pytest.raises(TypeError,match="DetectionPolicy"):
        detect_l1(synthetic_gaps(gap_provenance,[]),{})


def test_duplicate_and_mixed_policy_rejected(gap_provenance):
    gaps = synthetic_gaps(gap_provenance,[("A","B",(1,)*3),("B","C",(2,)*3)])
    a,b = (prepare_target(t,DetectionPolicy()) for t in gaps.transitions)
    with pytest.raises(ValueError,match="Duplicate prepared target"):
        rank_prepared_targets((a,a))
    other = prepare_target(gaps.transitions[1],DetectionPolicy(min_observations=1))
    with pytest.raises(ValueError,match="one detection policy"):
        rank_prepared_targets((a,other))


@pytest.mark.parametrize("profile",["completion_only","singletons","inline","lifecycle",
                                    "uncorrelated","missing_completion","invalid_redundant_queue","missing_resource_role"])
def test_real_mining_l1(mining_helpers,profile):
    gaps = mining_helpers(profile)
    before = gaps.model_dump_json()
    for policy in (DetectionPolicy(),DetectionPolicy(min_observations=1,min_distinct_cases=1)):
        result = detect_l1(gaps,policy)
        assert_oracle(gaps,result,policy)
        assert {a.target.identity for a in result} == {e.target.identity for e in build_reference_comparator(gaps).entries}
    assert gaps.model_dump_json() == before
