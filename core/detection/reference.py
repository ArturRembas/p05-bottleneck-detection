"""Unfiltered exact mean-gap comparator for the trusted mining workflow.

This comparator ranks observed canonical-event gaps, not queue waiting
times or capacity constraints. Source verification belongs to run_mining
and the integrated detection service.
"""

from core.models.detection import TransitionTarget
from core.models.detection_assessment import ExactRankingScore
from core.models.detection_ranking import (
    ReferenceComparator,
    ReferenceTransitionRank,
)
from core.models.mining import InterEventGapsResult


def build_reference_comparator(
    gaps: InterEventGapsResult,
) -> ReferenceComparator:
    """Rank every observed transition, including singleton and zero means.

    Reuse verified support and descriptive statistics. Extract only the exact
    sum from the existing gap evidence; do not rediscover or recalculate
    descriptive statistics. Equal rational means share a dense rank.
    """
    if not isinstance(gaps, InterEventGapsResult):
        raise TypeError("Expected an InterEventGapsResult")

    rows = []
    for distribution in gaps.transitions:
        target = TransitionTarget(
            source_activity=distribution.source_activity,
            target_activity=distribution.target_activity,
        )
        score = ExactRankingScore(
            total_duration_microseconds=sum(
                gap.duration_microseconds for gap in distribution.evidence
            ),
            sample_count=len(distribution.evidence),
        )
        rows.append((score.mean_microseconds, target, score, distribution))

    rows.sort(key=lambda row: (-row[0], row[1].identity))

    entries = []
    previous_mean = None
    rank = 0

    for mean, target, score, distribution in rows:
        if mean != previous_mean:
            rank += 1
        entries.append(
            ReferenceTransitionRank(
                target=target,
                support=distribution.support,
                statistics=distribution.statistics,
                score=score,
                rank=rank,
            )
        )
        previous_mean = mean

    return ReferenceComparator(entries=tuple(entries))
