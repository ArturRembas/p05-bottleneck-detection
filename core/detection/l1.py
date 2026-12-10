"""Supported L1 detection over observed canonical-event gaps.

No queue waiting, capacity constraint, severity or causal inference.
Source verification and execution outcomes belong to the service boundary.
"""

from core.detection.eligibility import prepare_target
from core.detection.supported_ranking import rank_prepared_targets
from core.models.detection import DetectionPolicy
from core.models.detection_assessment import TargetAssessment
from core.models.mining import InterEventGapsResult


def detect_l1(
    gaps: InterEventGapsResult,
    policy: DetectionPolicy,
) -> tuple[TargetAssessment, ...]:
    """Return one assessment per observed directed transition.

    Input is a trusted completed gap result. An empty inventory represents
    no adjacent observations, not a fabricated zero-valued transition.
    """
    if not isinstance(gaps, InterEventGapsResult):
        raise TypeError("Expected an InterEventGapsResult")
    if not isinstance(policy, DetectionPolicy):
        raise TypeError("Expected a DetectionPolicy")
    return rank_prepared_targets(tuple(
        prepare_target(distribution, policy) for distribution in gaps.transitions
    ))
