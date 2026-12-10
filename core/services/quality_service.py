"""Integrated deterministic quality and capability assessment.

This service combines quality diagnostics, analytical capability
assessments and resolved occurrence evidence.

It does not execute process mining algorithms, calculate durations
or authorize subsequent analytical operations.
"""

from dataclasses import dataclass

from pydantic import TypeAdapter

from core.capabilities.resource import (
    assess_resource_and_advanced_capabilities,
)

from core.capabilities.structural import (
    assess_structural_capabilities,
)

from core.capabilities.temporal import (
    TemporalAssessmentResult,
    assess_temporal_capabilities,
)

from core.models.capabilities import CapabilityReport

from core.models.common import NonBlankString

from core.models.mapping_context import VerifiedMappingContext

from core.models.quality import QualityReport

from core.models.validation import ValidationResult

from core.quality.assessment import build_quality_report

from core.quality.occurrence_consistency import (
    assess_occurrence_quality,
)

from core.services.ingestion_service import IngestionResult


@dataclass(frozen=True, slots=True)
class QualityCapabilityResult:
    """Internal aggregate of consistent assessment artifacts.

    Instances must originate from the trusted assessment service.
    This aggregate is not an authentication or authorization token.
    """

    quality_report: QualityReport

    capability_report: CapabilityReport

    temporal_assessment: TemporalAssessmentResult

    @property
    def mapping_context(self) -> VerifiedMappingContext:

        return self.temporal_assessment.mapping_context


def assess_quality_and_capabilities(
    ingestion: IngestionResult,
    *,
    capability_report_ref: str,
) -> QualityCapabilityResult:
    """Build the integrated assessment atomically.

    All results describe the same successfully ingested log
    and the same verified mapping context.

    Occurrence resolution is executed once and its results
    are shared between temporal capability assessment and
    occurrence-level quality diagnostics.

    Exceptions propagate to the application boundary.
    No partial integrated result is returned.
    """

    if not isinstance(ingestion, IngestionResult):

        raise TypeError(
            "Integrated assessment requires an IngestionResult"
        )

    if (
        not ingestion.is_successful
        or ingestion.canonical_log is None
    ):

        raise ValueError(
            "Integrated assessment requires successful ingestion"
        )

    if ingestion.mapping_context is None:

        raise ValueError(
            "Integrated assessment requires a verified "
            "mapping context"
        )

    report_ref = TypeAdapter(
        NonBlankString
    ).validate_python(
        capability_report_ref
    )

    # Temporal assessment verifies the log binding and
    # resolves occurrence evidence exactly once.

    temporal = assess_temporal_capabilities(
        ingestion
    )

    structural = assess_structural_capabilities(
        ingestion
    )

    resource = assess_resource_and_advanced_capabilities(
        ingestion
    )

    base_quality = build_quality_report(
        ingestion
    )

    occurrence_quality = assess_occurrence_quality(
        temporal.occurrences
    )

    combined_diagnostics = ValidationResult(
        issues=(
            *base_quality.assessment_diagnostics.issues,
            *occurrence_quality.issues,
        )
    )

    # Revalidate the complete model instead of using an
    # unchecked model_copy(update=...).

    quality_report = QualityReport.model_validate({
        **base_quality.model_dump(mode="python"),
        "assessment_diagnostics": combined_diagnostics,
    })

    capability_report = CapabilityReport(
        capability_report_ref=report_ref,
        provenance=quality_report.provenance,
        assessments=(
            *structural,
            *temporal.assessments,
            *resource,
        ),
    )

    return QualityCapabilityResult(
        quality_report=quality_report,
        capability_report=capability_report,
        temporal_assessment=temporal,
    )
