"""Internal analytical execution outcomes for P05.

Evidence availability, algorithm implementation and execution
outcomes are independent concerns.

These models do not establish authorization or authenticity
and are not public API contracts.
"""

from enum import StrEnum
from typing import Self

from pydantic import ConfigDict, model_validator

from core.models.capabilities import (
    Capability,
    CapabilityAssessment,
    EvidenceStatus,
    ImplementationStatus,
)

from core.models.common import DomainModel

from core.models.mining import (
    CaseSpanResult,
    FrequencyDFG,
    InterEventGapsResult,
    ObservedRepetitionsResult,
    OccurrencePerformanceResult,
    ProcessVariantsResult,
    ResourceGroupingResult,
)


class AnalysisExecutionStatus(StrEnum):
    """Outcome of an analytical execution attempt."""

    COMPLETED = "completed"

    SKIPPED_UNAVAILABLE_EVIDENCE = (
        "skipped_unavailable_evidence"
    )

    SKIPPED_NOT_IMPLEMENTED = (
        "skipped_not_implemented"
    )

    FAILED = "failed"


class AnalysisFailureCode(StrEnum):
    """Sanitized internal analytical failure classification."""

    EXECUTION_ERROR = "execution_error"

    INVALID_ANALYTICAL_RESULT = (
        "invalid_analytical_result"
    )


AnalysisResult = (
    FrequencyDFG
    | ProcessVariantsResult
    | ObservedRepetitionsResult
    | InterEventGapsResult
    | CaseSpanResult
    | OccurrencePerformanceResult
    | ResourceGroupingResult
)


_RESULT_TYPES = {
    Capability.FREQUENCY_DFG: FrequencyDFG,
    Capability.PROCESS_VARIANTS: ProcessVariantsResult,
    Capability.OBSERVED_REPETITIONS: ObservedRepetitionsResult,
    Capability.INTER_EVENT_GAPS: InterEventGapsResult,
    Capability.OBSERVED_CASE_SPAN: CaseSpanResult,
    Capability.PROCESSING_DURATION: OccurrencePerformanceResult,
    Capability.QUEUE_WAITING_TIME: OccurrencePerformanceResult,
    Capability.RESOURCE_GROUPING: ResourceGroupingResult,
}


class AnalysisOutcome(DomainModel):
    """Execution outcome for one analytical capability.

    The assessment describes the evidence and implementation
    state applicable to this execution.

    A completed descriptive inventory may contain no admissible
    numerical measures. Completion does not imply availability.

    The assessment must originate from the trusted application
    execution context, not from an arbitrary external caller.
    """

    model_config = ConfigDict(frozen=True)

    assessment: CapabilityAssessment

    status: AnalysisExecutionStatus

    result: AnalysisResult | None = None

    failure_code: AnalysisFailureCode | None = None

    @property
    def capability(self) -> Capability:

        return self.assessment.capability

    @property
    def is_completed(self) -> bool:

        return self.status == AnalysisExecutionStatus.COMPLETED

    @model_validator(mode="after")
    def validate_outcome(self) -> Self:

        implemented = (
            self.assessment.implementation_status
            == ImplementationStatus.IMPLEMENTED
        )

        if self.status == AnalysisExecutionStatus.FAILED:

            if self.failure_code is None:

                raise ValueError(
                    "Failed execution requires a failure code"
                )

        elif self.failure_code is not None:

            raise ValueError(
                "Only failed execution may contain a failure code"
            )

        if self.status == AnalysisExecutionStatus.COMPLETED:

            if not implemented:

                raise ValueError(
                    "Completed execution requires an implemented capability"
                )

            if self.result is None:

                raise ValueError(
                    "Completed execution requires an analytical result"
                )

            self._validate_completed_result()

        else:

            if self.result is not None:

                raise ValueError(
                    "Non-completed execution cannot contain a result"
                )

            if (
                self.status
                == AnalysisExecutionStatus.SKIPPED_NOT_IMPLEMENTED
            ):

                if implemented:

                    raise ValueError(
                        "Implemented capability cannot be skipped "
                        "as not implemented"
                    )

            else:

                if not implemented:

                    raise ValueError(
                        "Execution outcome requires an implemented capability"
                    )

                if (
                    self.status
                    == AnalysisExecutionStatus.SKIPPED_UNAVAILABLE_EVIDENCE
                    and self.assessment.evidence_status
                    != EvidenceStatus.UNAVAILABLE
                ):

                    raise ValueError(
                        "Evidence-based skipping requires unavailable evidence"
                    )

        return self

    def _validate_completed_result(self) -> None:

        expected_type = _RESULT_TYPES.get(
            self.capability
        )

        if (
            expected_type is None
            or type(self.result) is not expected_type
        ):

            raise ValueError(
                "Result type does not match analytical capability"
            )

        if isinstance(
            self.result,
            OccurrencePerformanceResult,
        ):

            if self.result.metric != self.capability:

                raise ValueError(
                    "Occurrence metric does not match capability"
                )

        support = self.result.support

        if (
            support.evidence_status
            != self.assessment.evidence_status
        ):

            raise ValueError(
                "Result evidence status differs from assessment"
            )

        if support.coverage != self.assessment.coverage:

            raise ValueError(
                "Result coverage differs from assessment"
            )

        if not set(
            self.assessment.limitations
        ).issubset(support.limitations):

            raise ValueError(
                "Result does not preserve assessment limitations"
            )
