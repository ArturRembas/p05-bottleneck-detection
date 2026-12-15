"""Domain models for deterministic analytical capability assessment.

Evidence availability is independent of software implementation
and application execution authorization.
"""

from enum import StrEnum
from typing import Literal, Self

from pydantic import ConfigDict, model_validator

from core.models.common import (
    DomainModel,
    NonBlankString,
    NonNegativeInteger,
)

from core.models.quality import QualityProvenance


class Capability(StrEnum):
    """Analytical capabilities derived from the SC-07 matrix."""

    FREQUENCY_DFG = "frequency_dfg"

    PROCESS_VARIANTS = "process_variants"

    OBSERVED_REPETITIONS = "observed_repetitions"

    INTER_EVENT_GAPS = "inter_event_gaps"

    OBSERVED_CASE_SPAN = "observed_case_span"

    PROCESSING_DURATION = "processing_duration"

    QUEUE_WAITING_TIME = "queue_waiting_time"

    RESOURCE_GROUPING = "resource_grouping"

    WAITING_TIME_DYNAMICS = "waiting_time_dynamics"

    QUEUE_LENGTH = "queue_length"

    RESOURCE_UTILIZATION = "resource_utilization"

    CAPACITY_BOTTLENECK_ASSESSMENT = (
        "capacity_bottleneck_assessment"
    )


class EvidenceStatus(StrEnum):

    AVAILABLE = "available"

    PARTIAL = "partial"

    UNAVAILABLE = "unavailable"


class ImplementationStatus(StrEnum):

    IMPLEMENTED = "implemented"

    NOT_IMPLEMENTED = "not_implemented"


class EvidenceUnit(StrEnum):

    EVENT = "event"

    ADJACENT_PAIR = "adjacent_pair"

    OCCURRENCE = "occurrence"

    CASE = "case"

    RESOURCE = "resource"


class EvidenceCoverage(DomainModel):
    """Quantitative coverage within a declared evidence scope.

    A missing denominator means that the reference population
    cannot be reliably determined.

    A zero denominator means that the known population is empty.
    Neither condition implies a numerical coverage ratio.
    """

    model_config = ConfigDict(frozen=True)

    unit: EvidenceUnit

    eligible_count: NonNegativeInteger

    denominator: NonNegativeInteger | None

    @property
    def coverage_ratio(self) -> float | None:

        if self.denominator is None or self.denominator == 0:

            return None

        return self.eligible_count / self.denominator

    @model_validator(mode="after")
    def validate_coverage(self) -> Self:

        if (
            self.denominator is not None
            and self.eligible_count > self.denominator
        ):

            raise ValueError(
                "Eligible evidence exceeds the denominator"
            )

        return self


class CapabilityAssessment(DomainModel):
    """Evidence and implementation assessment for one capability.

    The scope identifies the analyzed view and interpretation.

    This model does not itself execute or authorize an analysis.
    """

    model_config = ConfigDict(frozen=True)

    capability: Capability

    evidence_status: EvidenceStatus

    implementation_status: ImplementationStatus

    scope: NonBlankString

    rationale: NonBlankString

    limitations: tuple[NonBlankString, ...] = ()

    coverage: EvidenceCoverage | None = None

    @property
    def can_execute(self) -> bool:
        """Technical availability, not application authorization."""

        return (
            self.implementation_status
            == ImplementationStatus.IMPLEMENTED
            and self.evidence_status
            != EvidenceStatus.UNAVAILABLE
        )

    @model_validator(mode="after")
    def validate_assessment(self) -> Self:

        status = self.evidence_status

        if (
            status != EvidenceStatus.AVAILABLE
            and not self.limitations
        ):

            raise ValueError(
                "Restricted evidence requires explicit limitations"
            )

        if self.coverage is None:

            return self

        eligible = self.coverage.eligible_count

        denominator = self.coverage.denominator

        if status == EvidenceStatus.AVAILABLE:

            if (
                denominator is None
                or eligible == 0
                or eligible != denominator
            ):

                raise ValueError(
                    "Available quantitative evidence requires "
                    "complete nonempty known coverage"
                )

        elif status == EvidenceStatus.PARTIAL:

            if eligible == 0:

                raise ValueError(
                    "Partial evidence requires admissible observations"
                )

        elif eligible != 0:

            raise ValueError(
                "Unavailable evidence cannot contain "
                "admissible observations"
            )

        return self


class CapabilityReport(DomainModel):
    """Versioned capability inventory for one canonical log.

    The initial report contains one assessment per capability,
    using a declared scope for each assessment.
    """

    model_config = ConfigDict(frozen=True)

    report_version: Literal["0.1.0"] = "0.1.0"

    capability_report_ref: NonBlankString

    provenance: QualityProvenance

    assessments: tuple[CapabilityAssessment, ...]

    @model_validator(mode="after")
    def validate_inventory(self) -> Self:

        capabilities = [
            entry.capability
            for entry in self.assessments
        ]

        if len(capabilities) != len(set(capabilities)):

            raise ValueError(
                "Duplicate capability assessments"
            )

        if set(capabilities) != set(Capability):

            raise ValueError(
                "Capability report must cover the complete inventory"
            )

        return self
