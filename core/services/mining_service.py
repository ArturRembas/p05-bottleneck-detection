"""Integrated deterministic mining service.

The service derives evidence assessments and implementation
availability inside the trusted application workflow.

It executes registered analytical algorithms and preserves
independent results when a recognized analytical failure occurs.

This service is not an external authorization boundary.
"""

from dataclasses import dataclass

from pydantic import ValidationError

from core.mining.capability_projection import (
    project_execution_capabilities,
)

from core.mining.context import (
    prepare_mining_context,
)

from core.mining.pm4py_adapter import (
    InvalidDiscoveryResultError,
    MiningExecutionError,
)

from core.mining.registry import (
    EVENT_ALGORITHMS,
    OCCURRENCE_ALGORITHMS,
)

from core.mining.temporal_context import (
    prepare_temporal_mining_context,
)

from core.mining.result_verification import (
    InvalidAnalyticalResultError,
    SourceEvidenceVerifier,
)

from core.models.capabilities import Capability

from core.models.mining_outcomes import AnalysisOutcome

from core.models.mining_result import MiningResult

from core.services.ingestion_service import IngestionResult

from core.services.quality_service import (
    QualityCapabilityResult,
    assess_quality_and_capabilities,
)


@dataclass(frozen=True, slots=True)
class MiningServiceResult:
    """Combined assessment and analytical results."""

    quality_assessment: QualityCapabilityResult

    mining_result: MiningResult


def _execute_algorithm(
    assessment,
    algorithm,
    context,
    verifier: SourceEvidenceVerifier,
) -> AnalysisOutcome:
    """Execute one independent registered analysis.

    Recognized analytical failures are represented using
    controlled failure codes.

    Unexpected exceptions and infrastructure failures
    propagate to the application boundary.
    """

    try:

        result = algorithm(context)

        result = verifier.verify(
            assessment.capability,
            result,
        )

        return AnalysisOutcome(
            assessment=assessment,
            status="completed",
            result=result,
        )

    except MiningExecutionError:

        return AnalysisOutcome(
            assessment=assessment,
            status="failed",
            failure_code="execution_error",
        )

    except (
        InvalidDiscoveryResultError,
        InvalidAnalyticalResultError,
        ValidationError,
    ):

        return AnalysisOutcome(
            assessment=assessment,
            status="failed",
            failure_code="invalid_analytical_result",
        )


def run_mining(
    ingestion: IngestionResult,
    *,
    capability_report_ref: str,
    execution_capability_report_ref: str,
) -> MiningServiceResult:
    """Run the registered deterministic mining algorithms.

    Assessment and context preparation are shared across
    algorithms and must complete successfully before dispatch.

    Implemented inventory-producing algorithms are executed
    even when numerical evidence is unavailable.

    Cross-result validation is performed after all independent
    outcomes have been collected. Integration errors are not
    arbitrarily attributed to individual algorithms.
    """

    if not isinstance(ingestion, IngestionResult):

        raise TypeError(
            "Expected an IngestionResult"
        )

    if (
        not ingestion.is_successful
        or ingestion.canonical_log is None
    ):

        raise ValueError(
            "Mining requires successful ingestion"
        )

    if ingestion.mapping_context is None:

        raise ValueError(
            "Mining requires a verified mapping context"
        )

    quality = assess_quality_and_capabilities(
        ingestion,
        capability_report_ref=capability_report_ref,
    )

    original = quality.capability_report

    execution = project_execution_capabilities(
        original,
        execution_capability_report_ref=(
            execution_capability_report_ref
        ),
    )

    mining = prepare_mining_context(
        ingestion,
        execution,
    )

    temporal = prepare_temporal_mining_context(
        mining,
        quality,
    )

    verifier = SourceEvidenceVerifier(
        mining,
        temporal,
    )

    outcomes = []

    for capability in Capability:

        assessment = mining.assessment_for(
            capability
        )

        if capability in EVENT_ALGORITHMS:

            outcome = _execute_algorithm(
                assessment,
                EVENT_ALGORITHMS[capability],
                mining,
                verifier,
            )

        elif capability in OCCURRENCE_ALGORITHMS:

            outcome = _execute_algorithm(
                assessment,
                OCCURRENCE_ALGORITHMS[capability],
                temporal,
                verifier,
            )

        else:

            outcome = AnalysisOutcome(
                assessment=assessment,
                status="skipped_not_implemented",
            )

        outcomes.append(outcome)

    result = MiningResult(
        original_capability_report=original,
        execution_capability_report=execution,
        canonical_log_sha256=(
            mining.mapping_context.canonical_log_sha256
        ),
        mapping_revision_fingerprint=(
            mining.mapping_context.revision_fingerprint
        ),
        event_count=len(mining.log.events),
        case_count=len({
            event.case_id
            for event in mining.log.events
        }),
        outcomes=tuple(outcomes),
    )

    return MiningServiceResult(
        quality_assessment=quality,
        mining_result=result,
    )
