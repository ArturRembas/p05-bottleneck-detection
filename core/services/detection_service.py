"""Integrate deterministic detection over a trusted internal MiningResult.

An artifact reference is supplied by the trusted application workflow.
This service does not resolve or authorize it and is not an external boundary.
Upstream execution outcomes are preserved. Detector/integration errors
propagate rather than being misrepresented as upstream mining failures.
"""
from core.detection.l1 import detect_l1
from core.detection.l2 import detect_l2
from core.detection.reference import build_reference_comparator
from core.models.capabilities import Capability
from core.models.detection import DetectionPolicy, EvidenceCategory
from core.models.detection_assessment import ExactRankingScore, TargetAssessment
from core.models.detection_ranking import ReferenceComparator
from core.models.detection_result import (
    DetectionLevelAssessment, DetectionProvenance, DetectionResult,
)
from core.models.mining import InterEventGapsResult, OccurrencePerformanceResult
from core.models.mining_outcomes import AnalysisOutcome, AnalysisExecutionStatus
from core.models.mining_result import MiningResult


class DetectionSourceMismatchError(ValueError):
    """Detector projection does not faithfully describe its trusted input."""


def _verify_projection(
    distributions: dict,
    targets: tuple[TargetAssessment, ...],
) -> None:
    """Check complete target identity and exact analytical value preservation.

    The upstream mining service verifies source event and occurrence evidence.
    Here we check the detector projection, not repeat upstream analysis.
    """
    by_identity = {target.target.identity: target for target in targets}
    if len(by_identity) != len(targets) or by_identity.keys() != distributions.keys():
        raise DetectionSourceMismatchError("Detector target inventory differs from mining")
    for identity, distribution in distributions.items():
        target = by_identity[identity]
        if (target.support, target.statistics) != (
            distribution.support, distribution.statistics
        ):
            raise DetectionSourceMismatchError("Detector support or statistics differ from mining")
        evidence = distribution.evidence
        expected_score = ExactRankingScore(
            total_duration_microseconds=sum(item.duration_microseconds for item in evidence),
            sample_count=len(evidence),
        ) if evidence else None
        if target.score != expected_score:
            raise DetectionSourceMismatchError("Detector exact score differs from mining")


def _level(
    outcome: AnalysisOutcome,
    category: EvidenceCategory,
    policy: DetectionPolicy,
) -> DetectionLevelAssessment:
    fields = dict(
        evidence_category=category,
        source_assessment=outcome.assessment,
        execution_status=outcome.status,
        failure_code=outcome.failure_code,
    )
    if outcome.status != AnalysisExecutionStatus.COMPLETED:
        return DetectionLevelAssessment(**fields)

    source = outcome.result
    if category == EvidenceCategory.L1_DELAY_HOTSPOT:
        if not isinstance(source, InterEventGapsResult):
            raise DetectionSourceMismatchError("Completed L1 requires gap result")
        targets = detect_l1(source, policy)
        distributions = {item.transition: item for item in source.transitions}
    elif category == EvidenceCategory.L2_QUEUE_CANDIDATE:
        if not isinstance(source, OccurrencePerformanceResult):
            raise DetectionSourceMismatchError("Completed L2 requires waiting result")
        targets = detect_l2(source, policy)
        distributions = {(item.activity,): item for item in source.activities}
    else:
        raise DetectionSourceMismatchError("L3 is reserved and cannot be completed")

    _verify_projection(distributions, targets)
    return DetectionLevelAssessment(
        **fields, aggregate_support=source.support, targets=targets,
    )


def run_detection(
    mining: MiningResult,
    policy: DetectionPolicy,
    *,
    mining_artifact_ref: str,
) -> DetectionResult:
    """Build a coherent result from a trusted, already verified mining artifact.

    No ingestion, PM4Py, LLM or simulation is called. The policy is small and
    revalidated; the large trusted mining result is not serialized or copied.
    A nonblank reference alone is not proof of artifact identity.
    """
    if not isinstance(mining, MiningResult):
        raise TypeError("Expected a MiningResult")
    if not isinstance(policy, DetectionPolicy):
        raise TypeError("Expected a DetectionPolicy")
    policy = DetectionPolicy.model_validate(policy.model_dump())
    provenance = DetectionProvenance(
        mining_artifact_ref=mining_artifact_ref,
        original_capability_report_ref=mining.original_capability_report.capability_report_ref,
        execution_capability_report_ref=mining.execution_capability_report.capability_report_ref,
        canonical_log_sha256=mining.canonical_log_sha256,
        mapping_revision_fingerprint=mining.mapping_revision_fingerprint,
        event_count=mining.event_count,
        case_count=mining.case_count,
    )
    gaps = mining.outcome_for(Capability.INTER_EVENT_GAPS)
    waiting = mining.outcome_for(Capability.QUEUE_WAITING_TIME)
    capacity = mining.outcome_for(Capability.CAPACITY_BOTTLENECK_ASSESSMENT)

    l1 = _level(gaps, EvidenceCategory.L1_DELAY_HOTSPOT, policy)
    l2 = _level(waiting, EvidenceCategory.L2_QUEUE_CANDIDATE, policy)
    l3 = _level(capacity, EvidenceCategory.L3_CAPACITY_HYPOTHESIS, policy)
    # Integrated model checks reference inventory/values against the
    # already source-checked L1 projection; ranks are validated separately.
    reference = (
        build_reference_comparator(gaps.result)
        if gaps.status == AnalysisExecutionStatus.COMPLETED
        else ReferenceComparator(entries=())
    )
    return DetectionResult(
        provenance=provenance, policy=policy, reference_comparator=reference,
        l1=l1, l2=l2, l3=l3,
    )
