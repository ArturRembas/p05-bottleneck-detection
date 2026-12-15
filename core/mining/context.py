"""Shared internal context for deterministic mining algorithms.

The context binds analytical inputs to inherited ingestion
and capability assessment information.

Consistency checks do not authenticate caller-created objects
or authorize analytical execution.
"""

from dataclasses import dataclass

from core.models.capabilities import (
    Capability,
    CapabilityAssessment,
    CapabilityReport,
)

from core.models.event_log import CanonicalEventLog

from core.services.ingestion_service import IngestionResult

from core.models.mapping_context import VerifiedMappingContext

from core.models.mining import (
    AnalysisView,
    MetricSupport,
    MiningProvenance,
)

from core.quality.assessment import build_quality_report


@dataclass(frozen=True, slots=True)
class MiningContext:
    """Prepared internal inputs shared by mining algorithms.

    Instances must be constructed through the preparation
    function inside the trusted application workflow.

    This dataclass is not an authenticated execution token.
    """

    source_ingestion: IngestionResult

    log: CanonicalEventLog

    mapping_context: VerifiedMappingContext

    capability_report: CapabilityReport

    def assessment_for(
        self,
        capability: Capability,
    ) -> CapabilityAssessment:

        for assessment in self.capability_report.assessments:

            if assessment.capability == capability:

                return assessment

        raise KeyError(capability)

    def provenance_for(
        self,
        *,
        view: AnalysisView,
        algorithm_id: str,
        algorithm_version: str,
    ) -> MiningProvenance:

        return MiningProvenance(
            quality_provenance=(
                self.capability_report.provenance
            ),
            capability_report_ref=(
                self.capability_report.capability_report_ref
            ),
            canonical_log_fingerprint_version=(
                self.mapping_context.canonical_log_fingerprint_version
            ),
            canonical_log_sha256=(
                self.mapping_context.canonical_log_sha256
            ),
            mapping_fingerprint_version=(
                self.mapping_context.fingerprint_version
            ),
            mapping_revision_fingerprint=(
                self.mapping_context.revision_fingerprint
            ),
            view=view,
            algorithm_id=algorithm_id,
            algorithm_version=algorithm_version,
        )

    def support_for(
        self,
        capability: Capability,
        *,
        distinct_case_count: int,
    ) -> MetricSupport:

        assessment = self.assessment_for(capability)

        if assessment.coverage is None:

            raise ValueError(
                "Analytical metric requires explicit evidence coverage"
            )

        return MetricSupport(
            coverage=assessment.coverage,
            distinct_case_count=distinct_case_count,
            evidence_status=assessment.evidence_status,
            limitations=assessment.limitations,
        )


def prepare_mining_context(
    ingestion: IngestionResult,
    capability_report: CapabilityReport,
) -> MiningContext:
    """Prepare consistent internal inputs for mining.

    The capability report may be the original evidence report
    or a validated implementation-status projection.

    No implementation status is changed by this function.
    """

    if not isinstance(ingestion, IngestionResult):

        raise TypeError(
            "Expected an IngestionResult"
        )

    if not isinstance(capability_report, CapabilityReport):

        raise TypeError(
            "Expected a CapabilityReport"
        )

    if (
        not ingestion.is_successful
        or ingestion.canonical_log is None
    ):

        raise ValueError(
            "Mining requires successful ingestion"
        )

    mapping_context = ingestion.mapping_context

    if mapping_context is None:

        raise ValueError(
            "Mining requires a verified mapping context"
        )

    log = ingestion.canonical_log

    mapping_context.assert_matches_log(log)

    expected_provenance = build_quality_report(
        ingestion
    ).provenance

    if (
        capability_report.provenance
        != expected_provenance
    ):

        raise ValueError(
            "Capability report provenance differs from ingestion"
        )

    return MiningContext(
        source_ingestion=ingestion,
        log=log,
        mapping_context=mapping_context,
        capability_report=capability_report,
    )
