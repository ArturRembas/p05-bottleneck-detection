"""Prepare trusted mining distributions for the supported detector.

No ranks are assigned here. Source authenticity and completeness are checked
at the integrated service boundary; this module does not resolve occurrences,
discover processes or infer waiting from observed adjacent gaps.
"""

from dataclasses import dataclass

from core.models.capabilities import Capability
from core.models.detection import (
    ActivityTarget,
    DetectionPolicy,
    DetectionTarget,
    EvidenceCategory,
    RankingStatus,
    TransitionTarget,
)
from core.models.detection_assessment import (
    ExactRankingScore,
    QuantitativeCoverageClass,
    RankingComparabilityClass,
    TargetAssessment,
    expected_ranking_status,
    quantitative_coverage_class,
    ranking_comparability_class,
)
from core.models.mining import (
    ActivityPerformance,
    AdjacentGapEvidence,
    AnalysisView,
    DurationStatistics,
    MetricSupport,
    OccurrenceIntervalEvidence,
    TransitionPerformance,
)


@dataclass(frozen=True, slots=True)
class PreparedTarget:
    """Internal intermediate, constructed from a verified distribution.

    Not a public finding or a persisted contract. The status RANKED here
    means eligible for ranking; only finalize() produces a TargetAssessment
    with a validated rank. Do not construct this intermediate from payloads.
    """

    evidence_category: EvidenceCategory
    metric: Capability
    view: AnalysisView
    target: DetectionTarget
    policy: DetectionPolicy
    support: MetricSupport
    statistics: DurationStatistics | None
    score: ExactRankingScore | None

    @property
    def ranking_status(self) -> RankingStatus:
        return expected_ranking_status(self.support, self.score, self.policy)

    @property
    def coverage_class(self) -> QuantitativeCoverageClass:
        return quantitative_coverage_class(self.support)

    @property
    def comparability_class(self) -> RankingComparabilityClass | None:
        return ranking_comparability_class(self.support)

    def finalize(self, *, rank: int | None = None) -> TargetAssessment:
        """Validate a final assessment after external rank assignment."""
        return TargetAssessment(
            evidence_category=self.evidence_category,
            metric=self.metric,
            view=self.view,
            target=self.target,
            policy=self.policy,
            support=self.support,
            statistics=self.statistics,
            score=self.score,
            ranking_status=self.ranking_status,
            rank=rank,
        )


def _exact_score(
    evidence: tuple[AdjacentGapEvidence, ...] | tuple[OccurrenceIntervalEvidence, ...],
) -> ExactRankingScore | None:
    if not evidence:
        return None
    return ExactRankingScore(
        total_duration_microseconds=sum(item.duration_microseconds for item in evidence),
        sample_count=len(evidence),
    )


def prepare_target(
    distribution: TransitionPerformance | ActivityPerformance,
    policy: DetectionPolicy,
) -> PreparedTarget:
    """Reuse the inherited support and statistics, extracting the exact sum.

    Only L1 observed transition gaps and L2 correlated activity waiting
    distributions are supported. The input must originate from the trusted
    mining workflow; local validation is not source verification.
    """
    if not isinstance(policy, DetectionPolicy):
        raise TypeError("Expected a DetectionPolicy")
    if isinstance(distribution, TransitionPerformance):
        category = EvidenceCategory.L1_DELAY_HOTSPOT
        metric = Capability.INTER_EVENT_GAPS
        view = AnalysisView.CANONICAL_EVENT
        target = TransitionTarget(
            source_activity=distribution.source_activity,
            target_activity=distribution.target_activity,
        )
    elif isinstance(distribution, ActivityPerformance):
        if distribution.metric != Capability.QUEUE_WAITING_TIME:
            raise ValueError("Only queue waiting distributions can support L2")
        category = EvidenceCategory.L2_QUEUE_CANDIDATE
        metric = Capability.QUEUE_WAITING_TIME
        view = AnalysisView.RESOLVED_OCCURRENCE
        target = ActivityTarget(activity=distribution.activity)
    else:
        raise TypeError("Expected a TransitionPerformance or ActivityPerformance")

    prepared = PreparedTarget(
        evidence_category=category,
        metric=metric,
        view=view,
        target=target,
        policy=policy,
        support=distribution.support,
        statistics=distribution.statistics,
        score=_exact_score(distribution.evidence),
    )
    # Fail early on inconsistent score/population; do not assign a fake rank.
    expected_ranking_status(prepared.support, prepared.score, policy)
    return prepared
