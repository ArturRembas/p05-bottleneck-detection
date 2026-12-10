"""Integrated internal detector result, experimental WP-M2-06.

The artifact reference must identify an exact trusted mining result.
Model consistency does not establish source fidelity or authorization.
"""
from typing import Literal, Self

from pydantic import ConfigDict, model_validator

from core.models.capabilities import (
    Capability, CapabilityAssessment, EvidenceStatus, EvidenceUnit,
    ImplementationStatus,
)
from core.models.common import DomainModel, NonBlankString, PositiveInteger, SHA256Hex
from core.models.detection import DetectionPolicy, EvidenceCategory, RankingStatus
from core.models.detection_assessment import TargetAssessment
from core.models.detection_ranking import (
    AnalysisScope, RankingGroupKey, ReferenceComparator, SupportedRankingGroup,
)
from core.models.mining import MetricSupport
from core.models.mining_outcomes import AnalysisExecutionStatus, AnalysisFailureCode


_LEVEL_CAPABILITIES = {
    EvidenceCategory.L1_DELAY_HOTSPOT: Capability.INTER_EVENT_GAPS,
    EvidenceCategory.L2_QUEUE_CANDIDATE: Capability.QUEUE_WAITING_TIME,
    EvidenceCategory.L3_CAPACITY_HYPOTHESIS: Capability.CAPACITY_BOTTLENECK_ASSESSMENT,
}


class DetectionProvenance(DomainModel):
    """Identity of the trusted mining artifact and detector rule.

    References are opaque internal identifiers, not credentials.
    Their actual resolution is an application-service responsibility.
    """

    model_config = ConfigDict(frozen=True)

    mining_artifact_ref: NonBlankString
    original_capability_report_ref: NonBlankString
    execution_capability_report_ref: NonBlankString
    canonical_log_sha256: SHA256Hex
    mapping_revision_fingerprint: SHA256Hex
    event_count: PositiveInteger
    case_count: PositiveInteger
    rule_id: Literal["supported-mean-duration"] = "supported-mean-duration"
    rule_version: Literal["0.1.0"] = "0.1.0"
    scope: AnalysisScope = "full_observed_log"

    @model_validator(mode="after")
    def validate_provenance(self) -> Self:
        if self.event_count < self.case_count:
            raise ValueError("Case count exceeds event population")
        if self.original_capability_report_ref == self.execution_capability_report_ref:
            raise ValueError("Capability report references must be distinct")
        return self


class DetectionLevelAssessment(DomainModel):
    """Source execution and complete target inventory for one detector level.

    Counts and groups are projections, not independent mutable inventories.
    """

    model_config = ConfigDict(frozen=True)

    evidence_category: EvidenceCategory
    source_assessment: CapabilityAssessment
    execution_status: AnalysisExecutionStatus
    failure_code: AnalysisFailureCode | None = None
    aggregate_support: MetricSupport | None = None
    targets: tuple[TargetAssessment, ...] = ()

    @property
    def target_counts(self) -> dict[RankingStatus, int]:
        counts = dict.fromkeys(RankingStatus, 0)
        for target in self.targets:
            counts[target.ranking_status] += 1
        return counts

    @property
    def not_assessed(self) -> bool:
        return self.execution_status == AnalysisExecutionStatus.SKIPPED_NOT_IMPLEMENTED

    @property
    def ranking_groups(self) -> tuple[SupportedRankingGroup, ...]:
        groups: dict[RankingGroupKey, list[TargetAssessment]] = {}
        for target in self.targets:
            if target.ranking_status == RankingStatus.RANKED:
                key = RankingGroupKey.from_assessment(target)
                groups.setdefault(key, []).append(target)
        # Sort by claimed rank and identity, then validate exact score order.
        # This checks the ranks; it never silently repairs a wrong rank.
        return tuple(
            SupportedRankingGroup(
                key=key,
                entries=tuple(sorted(groups[key], key=lambda item: (item.rank, item.target.identity))),
            )
            for key in sorted(groups, key=lambda item: (
                item.metric.value, item.target_type.value, item.view.value,
                item.scope, item.comparability_class.value,
            ))
        )

    @model_validator(mode="after")
    def validate_level(self) -> Self:
        assessment = self.source_assessment
        status = self.execution_status
        if assessment.capability != _LEVEL_CAPABILITIES[self.evidence_category]:
            raise ValueError("Source capability differs from detector level")
        implemented = assessment.implementation_status == ImplementationStatus.IMPLEMENTED
        if self.evidence_category == EvidenceCategory.L3_CAPACITY_HYPOTHESIS:
            if status != AnalysisExecutionStatus.SKIPPED_NOT_IMPLEMENTED:
                raise ValueError("L3 is reserved and must remain not assessed")
        if (status == AnalysisExecutionStatus.FAILED) != (self.failure_code is not None):
            raise ValueError("Only failed analysis requires a failure code")
        if status == AnalysisExecutionStatus.SKIPPED_NOT_IMPLEMENTED:
            if implemented:
                raise ValueError("Implemented capability cannot be skipped as not implemented")
        elif not implemented:
            raise ValueError("Execution requires an implemented capability")
        if status == AnalysisExecutionStatus.SKIPPED_UNAVAILABLE_EVIDENCE:
            if assessment.evidence_status != EvidenceStatus.UNAVAILABLE:
                raise ValueError("Evidence-based skip requires unavailable evidence")
        if status != AnalysisExecutionStatus.COMPLETED:
            if self.targets or self.aggregate_support is not None:
                raise ValueError("Non-completed level cannot contain target results")
            return self

        support = self.aggregate_support
        if support is None:
            raise ValueError("Completed level requires aggregate support")
        if (
            support.coverage != assessment.coverage
            or support.evidence_status != assessment.evidence_status
            or not set(assessment.limitations).issubset(support.limitations)
        ):
            raise ValueError("Aggregate support differs from source assessment")
        gap = assessment.capability == Capability.INTER_EVENT_GAPS
        expected_unit = EvidenceUnit.ADJACENT_PAIR if gap else EvidenceUnit.OCCURRENCE
        if support.coverage.unit != expected_unit:
            raise ValueError("Aggregate evidence unit differs from level")
        if not gap and not self.targets:
            raise ValueError("Completed waiting inventory requires activities")
        identities = set()
        for target in self.targets:
            if target.evidence_category != self.evidence_category:
                raise ValueError("Target category differs from level")
            if target.target.identity in identities:
                raise ValueError("Duplicate level target")
            identities.add(target.target.identity)
            if support.evidence_status == EvidenceStatus.AVAILABLE and (
                target.support.evidence_status != EvidenceStatus.AVAILABLE
            ):
                raise ValueError("Available aggregate cannot contain restricted targets")
        if sum(t.support.eligible_count for t in self.targets) != support.eligible_count:
            raise ValueError("Target inventory does not conserve eligible observations")
        denominators = [t.support.denominator for t in self.targets]
        expected_denominator = None if None in denominators else sum(denominators)
        if support.denominator != expected_denominator:
            raise ValueError("Target inventory does not conserve known denominator")
        cases = [t.support.distinct_case_count for t in self.targets]
        if not max(cases, default=0) <= support.distinct_case_count <= sum(cases):
            raise ValueError("Aggregate distinct cases outside target population bounds")
        # Validate each complete group as a projection of this inventory.
        self.ranking_groups
        return self


class DetectionResult(DomainModel):
    """Integrated result: one target inventory, derived groups and findings."""

    model_config = ConfigDict(frozen=True)

    provenance: DetectionProvenance
    policy: DetectionPolicy
    reference_comparator: ReferenceComparator
    l1: DetectionLevelAssessment
    l2: DetectionLevelAssessment
    l3: DetectionLevelAssessment

    @property
    def ranking_groups(self) -> tuple[SupportedRankingGroup, ...]:
        return self.l1.ranking_groups + self.l2.ranking_groups

    @property
    def findings(self) -> tuple[TargetAssessment, ...]:
        return tuple(entry for group in self.ranking_groups for entry in group.entries)

    @property
    def has_failures(self) -> bool:
        return any(level.execution_status == AnalysisExecutionStatus.FAILED
                   for level in (self.l1, self.l2, self.l3))

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        if (self.l1.evidence_category, self.l2.evidence_category, self.l3.evidence_category) != (
            EvidenceCategory.L1_DELAY_HOTSPOT,
            EvidenceCategory.L2_QUEUE_CANDIDATE,
            EvidenceCategory.L3_CAPACITY_HYPOTHESIS,
        ):
            raise ValueError("Integrated result requires L1, L2 and L3 in their declared roles")
        for level in (self.l1, self.l2, self.l3):
            if any(target.policy != self.policy for target in level.targets):
                raise ValueError("Target policy differs from integrated policy")
            support = level.aggregate_support
            if support is None:
                continue
            if support.distinct_case_count > self.provenance.case_count:
                raise ValueError("Contributing cases exceed source case population")
            if support.eligible_count > self.provenance.event_count or (
                support.denominator is not None and support.denominator > self.provenance.event_count
            ):
                raise ValueError("Metric population exceeds source event population")
        if self.l1.aggregate_support is not None:
            expected_pairs = self.provenance.event_count - self.provenance.case_count
            if self.l1.aggregate_support.eligible_count != expected_pairs:
                raise ValueError("L1 does not conserve canonical adjacent pairs")
        reference = {item.target.identity: item for item in self.reference_comparator.entries}
        targets = {item.target.identity: item for item in self.l1.targets}
        if reference.keys() != targets.keys():
            raise ValueError("Reference and L1 target inventories differ")
        for identity, entry in reference.items():
            target = targets[identity]
            if (entry.support, entry.statistics, entry.score) != (
                target.support, target.statistics, target.score
            ):
                raise ValueError("Reference and L1 analytical values differ")
        return self
