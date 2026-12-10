"""Internal detector vocabulary, policy and typed target identities.

Experimental WP-M2-06 candidate; independent of public API models.
Evidence categories do not express severity or causal confidence.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from core.models.common import (
    DomainModel,
    NonBlankString,
    PositiveInteger,
)


class EvidenceCategory(StrEnum):
    """Evidence categories; L3 is reserved, not an emitted finding."""

    L1_DELAY_HOTSPOT = "L1_delay_hotspot"
    L2_QUEUE_CANDIDATE = "L2_queue_candidate"
    L3_CAPACITY_HYPOTHESIS = "L3_capacity_hypothesis"


class TargetType(StrEnum):
    """Target kinds supported by the initial internal detector."""

    TRANSITION = "transition"
    ACTIVITY = "activity"


class RankingStatus(StrEnum):
    """Target-level ranking state, independent of evidence availability."""

    RANKED = "ranked"
    INSUFFICIENT_SUPPORT = "insufficient_support"
    NO_POSITIVE_SIGNAL = "no_positive_signal"
    UNAVAILABLE = "unavailable"


class DetectionPolicy(DomainModel):
    """Versioned candidate minimum-support guardrails, not significance tests."""

    model_config = ConfigDict(frozen=True)

    policy_version: Literal["0.1.0"] = "0.1.0"

    min_observations: PositiveInteger = 3
    min_distinct_cases: PositiveInteger = 3


class TransitionTarget(DomainModel):
    """Directed L1 target in the canonical event view."""

    model_config = ConfigDict(frozen=True)

    target_type: Literal[TargetType.TRANSITION] = TargetType.TRANSITION
    source_activity: NonBlankString
    target_activity: NonBlankString

    @property
    def identity(self) -> tuple[str, str]:
        """Preserve direction and exact canonical labels."""

        return self.source_activity, self.target_activity


class ActivityTarget(DomainModel):
    """L2 activity target in the resolved occurrence view."""

    model_config = ConfigDict(frozen=True)

    target_type: Literal[TargetType.ACTIVITY] = TargetType.ACTIVITY
    activity: NonBlankString

    @property
    def identity(self) -> tuple[str]:
        """Preserve the exact canonical activity label."""

        return (self.activity,)


DetectionTarget = Annotated[
    TransitionTarget | ActivityTarget,
    Field(discriminator="target_type"),
]
