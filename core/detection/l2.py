"""Supported L2 detection over correlated activity waiting intervals.

Only a trusted completed queue-waiting result is accepted. No processing
duration, station attribution, capacity or persistence inference.
"""
from core.detection.eligibility import prepare_target
from core.detection.supported_ranking import rank_prepared_targets
from core.models.capabilities import Capability
from core.models.detection import DetectionPolicy
from core.models.detection_assessment import TargetAssessment
from core.models.mining import OccurrencePerformanceResult


def detect_l2(
    waiting: OccurrencePerformanceResult,
    policy: DetectionPolicy,
) -> tuple[TargetAssessment, ...]:
    """Retain the complete activity inventory, including unavailable waits."""
    if not isinstance(waiting, OccurrencePerformanceResult):
        raise TypeError("Expected an OccurrencePerformanceResult")
    if waiting.metric != Capability.QUEUE_WAITING_TIME:
        raise ValueError("L2 requires queue waiting, not processing duration")
    if not isinstance(policy, DetectionPolicy):
        raise TypeError("Expected a DetectionPolicy")
    return rank_prepared_targets(tuple(
        prepare_target(distribution, policy) for distribution in waiting.activities
    ))
