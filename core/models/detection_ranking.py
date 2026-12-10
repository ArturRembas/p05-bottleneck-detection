"""Internal exact-ranking contracts for WP-M2-06.

Validate ordered inventories, not source completeness or authenticity.
The reference comparator is intentionally independent of support thresholds.
"""

from typing import Literal, Self

from pydantic import ConfigDict, model_validator

from core.models.capabilities import Capability, EvidenceUnit
from core.models.common import DomainModel, PositiveInteger
from core.models.detection import RankingStatus, TargetType, TransitionTarget
from core.models.detection_assessment import (
    ExactRankingScore,
    RankingComparabilityClass,
    TargetAssessment,
)
from core.models.mining import (
    AnalysisView,
    DurationStatistics,
    MAX_ELAPSED_MICROSECONDS,
    MetricSupport,
)


# No time-window filtering is implemented in the inherited mining baseline.
AnalysisScope = Literal["full_observed_log"]


class RankingGroupKey(DomainModel):
    """Identity of a comparable group within one trusted mining artifact."""

    model_config = ConfigDict(frozen=True)

    metric: Literal[Capability.INTER_EVENT_GAPS, Capability.QUEUE_WAITING_TIME]
    target_type: TargetType
    view: AnalysisView
    scope: AnalysisScope = "full_observed_log"
    comparability_class: RankingComparabilityClass

    @model_validator(mode="after")
    def validate_group_key(self) -> Self:
        expected = (
            (TargetType.TRANSITION, AnalysisView.CANONICAL_EVENT)
            if self.metric == Capability.INTER_EVENT_GAPS
            else (TargetType.ACTIVITY, AnalysisView.RESOLVED_OCCURRENCE)
        )
        if (self.target_type, self.view) != expected:
            raise ValueError("Ranking group metric, target kind and view disagree")
        return self

    @classmethod
    def from_assessment(cls, assessment: TargetAssessment) -> Self:
        """Only ranked targets belong to a supported ranking group."""
        if assessment.ranking_status != RankingStatus.RANKED:
            raise ValueError("Only ranked assessments belong to a ranking group")
        return cls(
            metric=assessment.metric,
            target_type=assessment.target.target_type,
            view=assessment.view,
            comparability_class=assessment.comparability_class,
        )


class ReferenceTransitionRank(DomainModel):
    """Unfiltered observed gap rank; not a supported bottleneck finding."""

    model_config = ConfigDict(frozen=True)

    target: TransitionTarget
    support: MetricSupport
    statistics: DurationStatistics
    score: ExactRankingScore
    rank: PositiveInteger

    @model_validator(mode="after")
    def validate_reference(self) -> Self:
        n = self.support.eligible_count
        if (
            self.support.coverage.unit != EvidenceUnit.ADJACENT_PAIR
            or n == 0
            or self.support.denominator != n
        ):
            raise ValueError("Reference rank requires a nonempty observed gap population")
        if self.score.sample_count != n or self.statistics.count != n:
            raise ValueError("Reference score and statistics must match support")
        total = self.score.total_duration_microseconds
        if (
            self.statistics.sum_seconds != total / 1_000_000
            or self.statistics.mean_seconds != self.score.mean_seconds
        ):
            raise ValueError("Reference statistics differ from exact score")
        if not self.statistics.positive_count <= total <= (
            self.statistics.positive_count * MAX_ELAPSED_MICROSECONDS
        ):
            raise ValueError("Reference exact total contradicts positive sample count")
        return self


def _validate_dense_order(
    entries: tuple[ReferenceTransitionRank, ...] | tuple[TargetAssessment, ...],
) -> None:
    """Check exact descending scores, dense ranks and lexical order of ties.

    Does not assign ranks. Completeness against the mining artifact is checked
    at the integrated service boundary.
    """
    seen = set()
    previous_score = None
    previous_identity = None
    expected_rank = 0

    for entry in entries:
        identity = entry.target.identity
        if identity in seen:
            raise ValueError("Duplicate ranking target")
        seen.add(identity)

        # Both caller contracts establish a score for every entry.
        assert entry.score is not None
        score = entry.score.mean_microseconds

        if previous_score is not None and score > previous_score:
            raise ValueError("Ranking must be ordered by descending exact mean")
        if score != previous_score:
            expected_rank += 1
        elif identity <= previous_identity:
            raise ValueError("Equal scores require lexical target order")
        if entry.rank != expected_rank:
            raise ValueError("Ranks must be dense and preserve exact ties")

        previous_score = score
        previous_identity = identity


class ReferenceComparator(DomainModel):
    """Unfiltered gap ranking over one complete observed-log view.

    Includes zero means and insufficiently supported transitions. An empty
    inventory is allowed; its cause belongs to the enclosing level outcome.
    """

    model_config = ConfigDict(frozen=True)

    metric: Literal[Capability.INTER_EVENT_GAPS] = Capability.INTER_EVENT_GAPS
    view: Literal[AnalysisView.CANONICAL_EVENT] = AnalysisView.CANONICAL_EVENT
    scope: AnalysisScope = "full_observed_log"
    entries: tuple[ReferenceTransitionRank, ...]

    @model_validator(mode="after")
    def validate_comparator(self) -> Self:
        _validate_dense_order(self.entries)
        return self


class SupportedRankingGroup(DomainModel):
    """One nonempty group of ranked targets, with no cross-group comparisons.

    Use as a projection of the enclosing target inventory, not as a second
    independently maintained finding inventory.
    """

    model_config = ConfigDict(frozen=True)

    key: RankingGroupKey
    entries: tuple[TargetAssessment, ...]

    @model_validator(mode="after")
    def validate_group(self) -> Self:
        if not self.entries:
            raise ValueError("Supported ranking group cannot be empty")
        policy = self.entries[0].policy
        for entry in self.entries:
            if RankingGroupKey.from_assessment(entry) != self.key:
                raise ValueError("Assessment does not belong to this ranking group")
            if entry.policy != policy:
                raise ValueError("Ranking group cannot mix support policies")
        _validate_dense_order(self.entries)
        return self
