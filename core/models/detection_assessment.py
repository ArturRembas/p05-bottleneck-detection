"""Internal target assessment contracts for the experimental detector.

These models validate local consistency, not source fidelity. The integrated
service must verify the assessments against the trusted mining artifact.
"""

from enum import StrEnum
from fractions import Fraction
from typing import Self

from pydantic import ConfigDict, model_validator

from core.models.capabilities import Capability, EvidenceStatus, EvidenceUnit
from core.models.common import DomainModel, NonNegativeInteger, PositiveInteger
from core.models.detection import (
    DetectionPolicy,
    DetectionTarget,
    EvidenceCategory,
    RankingStatus,
    TransitionTarget,
)
from core.models.mining import (
    AnalysisView,
    DurationStatistics,
    MAX_ELAPSED_MICROSECONDS,
    MetricSupport,
)


class QuantitativeCoverageClass(StrEnum):
    FULL = "full"
    PARTIAL = "partial"
    UNKNOWN = "unknown"


class RankingComparabilityClass(StrEnum):
    FULL = "full"
    RESTRICTED = "restricted"


class ExactRankingScore(DomainModel):
    """An exact mean of nonempty canonical duration samples."""

    model_config = ConfigDict(frozen=True)

    total_duration_microseconds: NonNegativeInteger
    sample_count: PositiveInteger

    @model_validator(mode="after")
    def validate_total(self) -> Self:
        if self.total_duration_microseconds > (
            self.sample_count * MAX_ELAPSED_MICROSECONDS
        ):
            raise ValueError("Total exceeds the canonical duration population bound")
        return self

    @property
    def mean_microseconds(self) -> Fraction:
        """Use this exact rational for comparisons and ties, not display floats."""
        return Fraction(self.total_duration_microseconds, self.sample_count)

    @property
    def mean_seconds(self) -> float:
        return self.total_duration_microseconds / (self.sample_count * 1_000_000)


def quantitative_coverage_class(support: MetricSupport) -> QuantitativeCoverageClass:
    """Empty known populations have no defined numerical ratio either."""
    if support.denominator in (None, 0):
        return QuantitativeCoverageClass.UNKNOWN
    if support.eligible_count == support.denominator:
        return QuantitativeCoverageClass.FULL
    return QuantitativeCoverageClass.PARTIAL


def ranking_comparability_class(support: MetricSupport) -> RankingComparabilityClass | None:
    """Retain restrictions even when numerical coverage equals one."""
    if support.evidence_status == EvidenceStatus.UNAVAILABLE:
        return None
    if support.evidence_status == EvidenceStatus.AVAILABLE:
        return RankingComparabilityClass.FULL
    return RankingComparabilityClass.RESTRICTED


def expected_ranking_status(
    support: MetricSupport,
    score: ExactRankingScore | None,
    policy: DetectionPolicy,
) -> RankingStatus:
    """Determine eligibility; does not assign a numerical rank."""
    n = support.eligible_count
    if n == 0:
        if score is not None:
            raise ValueError("Empty evidence cannot have an exact score")
        return RankingStatus.UNAVAILABLE
    if score is None or score.sample_count != n:
        raise ValueError("Exact score must match nonempty evidence count")
    if n < policy.min_observations or support.distinct_case_count < policy.min_distinct_cases:
        return RankingStatus.INSUFFICIENT_SUPPORT
    if score.total_duration_microseconds == 0:
        return RankingStatus.NO_POSITIVE_SIGNAL
    return RankingStatus.RANKED


class TargetAssessment(DomainModel):
    """Final local assessment; global ranks and artifact binding are checked later.

    The target and metric identify a distribution inside the enclosing mining
    artifact. A repeated policy is checked against the enclosing policy by the
    future integrated model. No raw interval evidence is copied here.
    """

    model_config = ConfigDict(frozen=True)

    evidence_category: EvidenceCategory
    metric: Capability
    view: AnalysisView
    target: DetectionTarget
    policy: DetectionPolicy
    support: MetricSupport
    statistics: DurationStatistics | None
    score: ExactRankingScore | None
    ranking_status: RankingStatus
    rank: PositiveInteger | None = None

    @property
    def coverage_class(self) -> QuantitativeCoverageClass:
        return quantitative_coverage_class(self.support)

    @property
    def comparability_class(self) -> RankingComparabilityClass | None:
        return ranking_comparability_class(self.support)

    @property
    def isolated_positive_wait(self) -> bool:
        return (
            self.metric == Capability.QUEUE_WAITING_TIME
            and self.statistics is not None
            and self.statistics.positive_count == 1
        )

    @property
    def detection_limitations(self) -> tuple[str, ...]:
        if self.isolated_positive_wait:
            return ("Only one eligible waiting interval is positive; this does not establish persistent congestion.",)
        return ()

    @model_validator(mode="after")
    def validate_assessment(self) -> Self:
        n = self.support.eligible_count
        if isinstance(self.target, TransitionTarget):
            expected = (
                EvidenceCategory.L1_DELAY_HOTSPOT,
                Capability.INTER_EVENT_GAPS,
                AnalysisView.CANONICAL_EVENT,
                EvidenceUnit.ADJACENT_PAIR,
            )
            # The inherited gap inventory contains observed transitions only.
            if n == 0 or self.support.denominator != n:
                raise ValueError("Transition assessment requires a nonempty observed gap population")
        else:
            expected = (
                EvidenceCategory.L2_QUEUE_CANDIDATE,
                Capability.QUEUE_WAITING_TIME,
                AnalysisView.RESOLVED_OCCURRENCE,
                EvidenceUnit.OCCURRENCE,
            )
        if (self.evidence_category, self.metric, self.view, self.support.coverage.unit) != expected:
            raise ValueError("Evidence category, metric, view and support unit must match target kind")

        status = expected_ranking_status(self.support, self.score, self.policy)
        if self.ranking_status != status:
            raise ValueError("Ranking status differs from evidence and policy")
        if (self.rank is not None) != (status == RankingStatus.RANKED):
            raise ValueError("Rank must be present exactly for ranked assessments")

        if n == 0:
            if self.statistics is not None:
                raise ValueError("Empty evidence cannot contain statistics")
            return self

        stats = self.statistics
        score = self.score
        # expected_ranking_status has already established a nonempty score.
        assert score is not None
        if stats is None or stats.count != n:
            raise ValueError("Statistics must match eligible observations")
        total = score.total_duration_microseconds
        if (
            stats.sum_seconds != total / 1_000_000
            or stats.mean_seconds != score.mean_seconds
        ):
            raise ValueError("Display statistics differ from exact score")
        if not stats.positive_count <= total <= (
            stats.positive_count * MAX_ELAPSED_MICROSECONDS
        ):
            raise ValueError("Exact total contradicts the positive sample count")
        return self
