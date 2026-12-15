"""Deterministic quality report construction.

This module assesses successful canonical ingestion outcomes.
It does not establish authorization, analytical capability
or persistent quality report storage.
"""

from core.models.quality import (
    ObservationCounts,
    QualityProvenance,
    QualityReport,
)

from core.quality.temporal_consistency import (
    assess_temporal_consistency,
)

from core.quality.completeness import (
    assess_completeness,
)

from core.services.ingestion_service import (
    IngestionResult,
)


def build_quality_report(
    ingestion: IngestionResult,
) -> QualityReport:
    """Build quality evidence from a successful ingestion result.

    The ingestion result must originate from the trusted
    application pipeline.

    Failed ingestion attempts remain represented by their
    original ingestion diagnostics.
    """

    if not isinstance(ingestion, IngestionResult):

        raise TypeError(
            "Quality assessment requires an IngestionResult"
        )

    log = ingestion.canonical_log

    source_count = ingestion.source_event_count

    if (
        not ingestion.is_successful
        or log is None
        or source_count is None
    ):

        raise ValueError(
            "Quality assessment requires successful ingestion"
        )

    metadata = log.metadata

    provenance = QualityProvenance(
        quality_report_ref=metadata.quality_report_ref,
        canonical_schema_version=metadata.schema_version,
        input_sha256=metadata.input_sha256,
        source_format=metadata.source_format,
        case_notion=metadata.case_notion,
        mapping_id=metadata.mapping_id,
        mapping_version=metadata.mapping_version,
        timestamp_semantics=metadata.timestamp_semantics,
    )

    counts = ObservationCounts(
        input_event_count=source_count,
        normalized_event_count=len(log.events),
        excluded_event_count=0,
        case_count=len({
            event.case_id
            for event in log.events
        }),
        activity_count=len({
            event.activity
            for event in log.events
        }),
    )

    return QualityReport(
        provenance=provenance,
        counts=counts,
        field_completeness=assess_completeness(log),
        ingestion_diagnostics=ingestion.diagnostics,
        assessment_diagnostics=assess_temporal_consistency(log),
    )
