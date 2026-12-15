"""Operational tests of the existing policy evaluator (WP-M2-06.3).

Use the same evaluator as TargetAssessment; no second production policy.
The oracle below derives counts from synthetic case/interval observations.
"""

import pytest

from core.models.capabilities import EvidenceCoverage, EvidenceUnit
from core.models.detection import DetectionPolicy, RankingStatus
from core.models.detection_assessment import (
    ExactRankingScore,
    expected_ranking_status,
)
from core.models.mining import MetricSupport


def support_for(rows, unit, denominator, status):
    return MetricSupport(
        coverage=EvidenceCoverage(
            unit=unit,
            eligible_count=len(rows),
            denominator=denominator,
        ),
        distinct_case_count=len({case for case, _ in rows}),
        evidence_status=status,
        limitations=() if status == "available" else ("Synthetic restriction",),
    )


def score_for(rows):
    if not rows:
        return None
    return ExactRankingScore(
        total_duration_microseconds=sum(duration for _, duration in rows),
        sample_count=len(rows),
    )


def populations(unit, rows):
    n = len(rows)
    if n == 0:
        yield 0, "unavailable"
        if unit == EvidenceUnit.OCCURRENCE:
            yield 3, "unavailable"
            yield None, "unavailable"
    else:
        yield n, "available"
        yield n, "partial"
        if unit == EvidenceUnit.OCCURRENCE:
            yield n + 2, "partial"
            yield None, "partial"


@pytest.mark.parametrize("min_n,min_c", [(1, 1), (3, 3), (3, 2),
                                        (2, 4), (5, 1), (7, 7)])
@pytest.mark.parametrize("unit", [EvidenceUnit.ADJACENT_PAIR, EvidenceUnit.OCCURRENCE])
def test_policy_population_grid(min_n, min_c, unit):
    policy = DetectionPolicy(min_observations=min_n, min_distinct_cases=min_c)
    # Independently enumerate feasible populations with 0--6 intervals,
    # including repetitions in the same case and isolated positive intervals.
    for denominator, status in populations(unit, []):
        support = support_for([], unit, denominator, status)
        assert expected_ranking_status(support, None, policy) == RankingStatus.UNAVAILABLE

    for n in range(1, 7):
        for c in range(1, n + 1):
            for positive in (False, True):
                rows = [(i % c, int(positive and i == n - 1)) for i in range(n)]
                # Independent population oracle: enough intervals and enough
                # distinct case identifiers; any positive interval means a
                # positive total because all durations are nonnegative.
                meets_population = (
                    len(rows) >= min_n
                    and len({case for case, _ in rows}) >= min_c
                )
                if not meets_population:
                    expected = RankingStatus.INSUFFICIENT_SUPPORT
                elif any(duration > 0 for _, duration in rows):
                    expected = RankingStatus.RANKED
                else:
                    expected = RankingStatus.NO_POSITIVE_SIGNAL
                score = score_for(rows)
                for denominator, status in populations(unit, rows):
                    support = support_for(rows, unit, denominator, status)
                    assert expected_ranking_status(support, score, policy) == expected, (
                        min_n, min_c, unit, rows, denominator, status
                    )


@pytest.mark.parametrize("rows,denominator,status,score,reason", [
    ([], 0, "unavailable", ExactRankingScore(total_duration_microseconds=0, sample_count=1),
     "Empty evidence"),
    ([(0, 0)], 1, "available", None, "nonempty evidence count"),
    ([(0, 1)], 1, "available", ExactRankingScore(total_duration_microseconds=1, sample_count=2),
     "nonempty evidence count"),
    ([(0, 1), (1, 0), (2, 0)], 3, "available",
     ExactRankingScore(total_duration_microseconds=1, sample_count=2), "nonempty evidence count"),
])
def test_inconsistent_score_rejected_before_policy(rows, denominator, status, score, reason):
    support = support_for(rows, EvidenceUnit.OCCURRENCE, denominator, status)
    with pytest.raises(ValueError, match=reason):
        expected_ranking_status(support, score, DetectionPolicy())


@pytest.mark.parametrize("duration,permissive_result", [
    (0, RankingStatus.NO_POSITIVE_SIGNAL),
    (1, RankingStatus.RANKED),
])
def test_policy_overrides_are_independent_and_do_not_mutate_evidence(duration, permissive_result):
    rows = [(0, 0), (0, 0), (1, duration)]
    support = support_for(rows, EvidenceUnit.OCCURRENCE, None, "partial")
    score = score_for(rows)
    original_support = support.model_dump_json()
    original_score = score.model_dump_json()
    default = DetectionPolicy()
    permissive = DetectionPolicy(min_observations=3, min_distinct_cases=2)
    stricter = DetectionPolicy(min_observations=4, min_distinct_cases=1)
    restored = DetectionPolicy.model_validate_json(permissive.model_dump_json())

    for policy, expected in (
        (default, RankingStatus.INSUFFICIENT_SUPPORT),
        (permissive, permissive_result),
        (stricter, RankingStatus.INSUFFICIENT_SUPPORT),
        (restored, permissive_result),
        (default, RankingStatus.INSUFFICIENT_SUPPORT),
    ):
        assert expected_ranking_status(support, score, policy) == expected
        assert support.model_dump_json() == original_support
        assert score.model_dump_json() == original_score
