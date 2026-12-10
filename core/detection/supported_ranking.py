"""Assign exact dense ranks to prepared targets within comparable groups.

Internal operation on one trusted analytical artifact and one policy.
The output is a canonical target inventory, not a global priority list.
"""

from fractions import Fraction

from core.detection.eligibility import PreparedTarget
from core.models.detection import RankingStatus
from core.models.detection_assessment import TargetAssessment
from core.models.detection_ranking import RankingGroupKey, SupportedRankingGroup


def rank_prepared_targets(
    prepared: tuple[PreparedTarget, ...],
) -> tuple[TargetAssessment, ...]:
    """Retain every target; rank only positive supported targets per group."""
    if not prepared:
        return ()

    policy = prepared[0].policy
    seen = set()
    groups: dict[RankingGroupKey, list[tuple[Fraction, PreparedTarget]]] = {}
    assessments = []
    for item in prepared:
        if item.policy != policy:
            raise ValueError("Prepared targets must use one detection policy")
        identity = (item.metric, item.target.target_type, item.view, item.target.identity)
        if identity in seen:
            raise ValueError("Duplicate prepared target")
        seen.add(identity)
        if item.ranking_status != RankingStatus.RANKED:
            assessments.append(item.finalize())
            continue

        # The policy has established a nonempty positive score.
        assert item.score is not None
        key = RankingGroupKey(
            metric=item.metric,
            target_type=item.target.target_type,
            view=item.view,
            comparability_class=item.comparability_class,
        )
        groups.setdefault(key, []).append((item.score.mean_microseconds, item))

    for key, rows in groups.items():
        rows.sort(key=lambda row: (-row[0], row[1].target.identity))
        previous_mean = None
        rank = 0
        entries = []
        for mean, item in rows:
            if mean != previous_mean:
                rank += 1
            entries.append(item.finalize(rank=rank))
            previous_mean = mean
        group = SupportedRankingGroup(key=key, entries=tuple(entries))
        assessments.extend(group.entries)

    return tuple(sorted(assessments, key=lambda item: (
        item.metric.value, item.target.target_type.value,
        item.view.value, item.target.identity,
    )))
