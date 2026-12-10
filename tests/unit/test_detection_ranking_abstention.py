"""WP-M2-06.9: cross-level ranking and abstention conformance.

Synthetic prepared rows exercise the internal ranking contract, not artifact
authenticity. Real profiles exercise both detectors on the same MiningResult.
"""
from fractions import Fraction
from pathlib import Path
import random
import runpy

import pytest

from core.detection.eligibility import PreparedTarget, prepare_target
from core.detection.l1 import detect_l1
from core.detection.l2 import detect_l2
from core.detection.reference import build_reference_comparator
from core.detection.supported_ranking import rank_prepared_targets
from core.models.capabilities import Capability, EvidenceCoverage
from core.models.detection import (
    ActivityTarget, DetectionPolicy, EvidenceCategory, TransitionTarget,
)
from core.models.detection_assessment import ExactRankingScore
from core.models.mining import AnalysisView, MetricSupport, duration_statistics_from_microseconds

# Each row: level, label, exact samples (us), distinct cases, denominator, evidence status.
ROWS = (
    ("L1", "A", (3, 9, 15), 3, 3, "available"),
    ("L1", "B", (9,) * 5, 5, 5, "available"),
    ("L1", "C", (4,) * 3, 3, 3, "available"),
    ("L1", "D", (1000,), 1, 1, "available"),
    ("L1", "E", (0,) * 3, 3, 3, "available"),
    ("L1", "F", (900,) * 3, 3, 3, "partial"),
    ("L1", "G", (800,) * 3, 3, 3, "partial"),
    ("L2", "A", (2**55,) * 3, 3, 3, "available"),
    ("L2", "B", (2**55+1,) * 3, 3, 3, "available"),
    ("L2", "C", (0, 0, 9), 3, 3, "available"),
    ("L2", "D", (100,) * 3, 1, 3, "available"),
    ("L2", "E", (0,), 1, 1, "available"),
    ("L2", "F", (90,) * 3, 3, 5, "partial"),
    ("L2", "G", (80,) * 3, 3, None, "partial"),
    ("L2", "H", (70,) * 3, 3, 3, "partial"),
    ("L2", "I", (), 0, 3, "unavailable"),
    ("L2", "J", (), 0, None, "unavailable"),
    ("L2", "K", (0,) * 3, 3, 3, "available"),
)


def make_prepared(row, policy):
    level, label, samples, cases, denominator, status = row
    l1 = level == "L1"
    n = len(samples)
    return PreparedTarget(
        evidence_category=(EvidenceCategory.L1_DELAY_HOTSPOT if l1
                           else EvidenceCategory.L2_QUEUE_CANDIDATE),
        metric=Capability.INTER_EVENT_GAPS if l1 else Capability.QUEUE_WAITING_TIME,
        view=AnalysisView.CANONICAL_EVENT if l1 else AnalysisView.RESOLVED_OCCURRENCE,
        target=TransitionTarget(source_activity="Source", target_activity=label) if l1
               else ActivityTarget(activity=label),
        policy=policy,
        support=MetricSupport(
            coverage=EvidenceCoverage(unit="adjacent_pair" if l1 else "occurrence",
                                      eligible_count=n, denominator=denominator),
            distinct_case_count=cases, evidence_status=status,
            limitations=() if status == "available" else ("Synthetic restriction",),
        ),
        statistics=duration_statistics_from_microseconds(samples),
        score=ExactRankingScore(total_duration_microseconds=sum(samples),
                                sample_count=n) if n else None,
    )


def oracle(rows, policy):
    # Independent status and rank oracle. No calls to production eligibility,
    # coverage classifiers, exact-score properties or ranking loop.
    expected = {}
    for key, samples, cases, denominator, evidence in rows:
        n = len(samples)
        mean = Fraction(sum(samples), n) if n else None
        status = ("unavailable" if not n else
                  "insufficient_support" if n < policy.min_observations
                  or cases < policy.min_distinct_cases else
                  "no_positive_signal" if not sum(samples) else "ranked")
        group = (key[0], evidence == "available") if n else None
        coverage = ("unknown" if denominator in (0, None) else
                    "full" if n == denominator else "partial")
        expected[key] = (mean, status, group, coverage)
    return {
        key: (mean, status, group, coverage,
              1+len({m for m,s,g,_ in expected.values()
                     if s == "ranked" and g == group and m > mean})
              if status == "ranked" else None)
        for key,(mean,status,group,coverage) in expected.items()
    }


def key_for(target):
    return (target.metric.value, target.target.identity)


def assert_oracle(assessments, rows, policy):
    expected = oracle(rows, policy)
    assert [key_for(a) for a in assessments] == sorted(expected)
    for a in assessments:
        mean, status, group, coverage, rank = expected[key_for(a)]
        assert a.policy == policy
        assert a.ranking_status == status
        assert a.rank == rank
        assert a.coverage_class == coverage
        assert a.comparability_class == (
            None if group is None else "full" if group[1] else "restricted"
        )
        assert (a.score.mean_microseconds if a.score else None) == mean
        assert (a.statistics is None) == (mean is None)
        assert a.evidence_category in ("L1_delay_hotspot", "L2_queue_candidate")


def synthetic_inputs(policy, rows=ROWS):
    prepared = tuple(make_prepared(row, policy) for row in rows)
    oracle_rows = [(key_for(p), row[2], row[3], row[4], row[5])
                   for p,row in zip(prepared, rows, strict=True)]
    return prepared, oracle_rows


@pytest.mark.parametrize("thresholds", [(1,1),(3,3),(3,1),(2,5),(100,100)])
def test_cross_group_rank_oracle(thresholds):
    policy = DetectionPolicy(min_observations=thresholds[0], min_distinct_cases=thresholds[1])
    prepared, rows = synthetic_inputs(policy)
    result = rank_prepared_targets(prepared)
    assert_oracle(result, rows, policy)
    for a in result:
        original = next(p for p in prepared if key_for(p) == key_for(a))
        assert a.support == original.support
        assert a.statistics == original.statistics
        assert a.score == original.score
    for seed in range(4):
        shuffled = list(prepared)
        random.Random(seed).shuffle(shuffled)
        assert rank_prepared_targets(tuple(shuffled)) == result


def test_cross_group_perturbation_isolation():
    policy = DetectionPolicy()
    prepared, _ = synthetic_inputs(policy)
    original = rank_prepared_targets(prepared)
    # Add a new leading candidate only to L2 restricted.
    extra = make_prepared(("L2","NEW",(1000,)*3,3,5,"partial"), policy)
    extended = rank_prepared_targets(prepared+(extra,))
    by_key = {key_for(a): a for a in extended}
    for a in original:
        b = by_key[key_for(a)]
        if a.metric == "queue_waiting_time" and a.comparability_class == "restricted" and a.rank is not None:
            assert b.rank == a.rank+1
            assert b.model_dump(exclude={"rank"}) == a.model_dump(exclude={"rank"})
        else:
            assert b == a
    assert by_key[key_for(extra)].rank == 1


def test_threshold_monotonicity_and_abstention():
    previous = None
    for threshold in (1,2,3,4,5,6,100):
        policy = DetectionPolicy(min_observations=threshold,min_distinct_cases=threshold)
        prepared, rows = synthetic_inputs(policy)
        result = rank_prepared_targets(prepared)
        assert_oracle(result, rows, policy)
        ranked = {key_for(a) for a in result if a.rank is not None}
        if previous is not None:
            assert ranked <= previous
        previous = ranked
    assert not previous
    assert len(result) == len(ROWS)
    assert {a.ranking_status.value for a in result} == {"unavailable","insufficient_support"}


def delta_us(delta):
    return delta.days*86_400_000_000 + delta.seconds*1_000_000 + delta.microseconds


@pytest.fixture(scope="module")
def mining_profiles():
    from core.services.mining_service import run_mining
    module = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                "integration" / "test_mining_service.py"))
    helpers = module["helpers"].__wrapped__()
    def run(profile):
        return run_mining(module["profile_ingestion"](helpers,profile),
                          capability_report_ref="ranking-cross-original",
                          execution_capability_report_ref="ranking-cross-execution").mining_result
    return run


@pytest.mark.parametrize("profile", ["completion_only","singletons","inline","lifecycle",
                                    "uncorrelated","missing_completion","invalid_redundant_queue",
                                    "missing_resource_role"])
def test_same_artifact_cross_level(mining_profiles, profile):
    result = mining_profiles(profile)
    before = result.model_dump_json()
    gaps = result.outcome_for(Capability.INTER_EVENT_GAPS).result
    waiting = result.outcome_for(Capability.QUEUE_WAITING_TIME).result
    rows = []
    for t in gaps.transitions:
        samples = [delta_us(e.target_timestamp-e.source_timestamp) for e in t.evidence]
        rows.append((("inter_event_gaps",t.transition),samples,
                     len({e.case_id for e in t.evidence}),t.support.denominator,
                     t.support.evidence_status.value))
    for a in waiting.activities:
        samples = [delta_us(e.occurrence.start.instant-e.occurrence.queue_entry.instant)
                   for e in a.evidence]
        rows.append((("queue_waiting_time",(a.activity,)),samples,
                     len({e.occurrence.case_id for e in a.evidence}),a.support.denominator,
                     a.support.evidence_status.value))
    reference = build_reference_comparator(gaps)
    for n,c in ((1,1),(3,3),(3,1),(2,5),(100,100)):
        policy = DetectionPolicy(min_observations=n,min_distinct_cases=c)
        separate = detect_l1(gaps,policy)+detect_l2(waiting,policy)
        combined = rank_prepared_targets(tuple(prepare_target(t,policy)
                                                for t in gaps.transitions+waiting.activities))
        assert combined == separate
        assert_oracle(combined, rows, policy)
        assert build_reference_comparator(gaps) == reference
        assert result.model_dump_json() == before
