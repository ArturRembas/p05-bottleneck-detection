"""Domain models for deterministic event-log quality assessment.

Quality evidence must remain distinct from analytical capability
and operational readiness.
"""

from enum import StrEnum
from typing import Literal, Self

from pydantic import ConfigDict, model_validator

from core.models.common import (
    DomainModel,
    NonBlankString,
    NonNegativeInteger,
    PositiveInteger,
    SHA256Hex,
    SchemaVersion,
    SourceFormat,
    TimestampSemantics,
)

from core.models.validation import ValidationResult


class CanonicalField(StrEnum):
    """Canonical source-derived fields assessed for completeness."""

    CASE_ID = "case_id"

    ACTIVITY = "activity"

    TIMESTAMP = "timestamp"

    EVENT_ID = "event_id"

    ACTIVITY_INSTANCE_ID = "activity_instance_id"

    RESOURCE_ID = "resource_id"

    LIFECYCLE = "lifecycle"

    START_TIMESTAMP = "start_timestamp"

    QUEUE_ENTRY = "queue_entry"


MANDATORY_FIELDS = frozenset({
    CanonicalField.CASE_ID,
    CanonicalField.ACTIVITY,
    CanonicalField.TIMESTAMP,
})


class QualityProvenance(DomainModel):
    """Identity of the canonical log assessed by the report.

    These references identify the assessment context.
    They do not independently establish trusted approval
    or persistent storage.
    """

    model_config = ConfigDict(frozen=True)

    quality_report_ref: NonBlankString

    canonical_schema_version: SchemaVersion

    input_sha256: SHA256Hex

    source_format: SourceFormat

    case_notion: NonBlankString

    mapping_id: NonBlankString

    mapping_version: PositiveInteger

    timestamp_semantics: TimestampSemantics


class ObservationCounts(DomainModel):
    """Counts for a successfully normalized event log."""

    model_config = ConfigDict(frozen=True)

    input_event_count: PositiveInteger

    normalized_event_count: PositiveInteger

    excluded_event_count: NonNegativeInteger = 0

    case_count: PositiveInteger

    activity_count: PositiveInteger

    @model_validator(mode="after")
    def validate_counts(self) -> Self:

        if self.excluded_event_count != 0:

            raise ValueError(
                "Successful ingestion cannot silently "
                "exclude source observations"
            )

        if (
            self.input_event_count
            != self.normalized_event_count
        ):

            raise ValueError(
                "Successful ingestion must preserve "
                "all source observations"
            )

        if self.case_count > self.normalized_event_count:

            raise ValueError(
                "Case count exceeds the observation count"
            )

        if self.activity_count > self.normalized_event_count:

            raise ValueError(
                "Activity count exceeds the observation count"
            )

        return self


class FieldCompleteness(DomainModel):
    """Canonical value presence for an individual field.

    A present value does not necessarily constitute
    semantically admissible analytical evidence.
    """

    model_config = ConfigDict(frozen=True)

    field: CanonicalField

    observation_count: PositiveInteger

    present_count: NonNegativeInteger

    missing_count: NonNegativeInteger

    @property
    def completeness_ratio(self) -> float:

        return (
            self.present_count / self.observation_count
        )

    @model_validator(mode="after")
    def validate_completeness(self) -> Self:

        if (
            self.present_count + self.missing_count
            != self.observation_count
        ):

            raise ValueError(
                "Present and missing counts must partition "
                "the assessed observations"
            )

        if (
            self.field in MANDATORY_FIELDS
            and self.missing_count != 0
        ):

            raise ValueError(
                "Mandatory canonical fields cannot be missing"
            )

        return self


class QualityReport(DomainModel):
    """Quality evidence for a successful canonical ingestion.

    This report describes observed data quality, not analytical
    capability, bottleneck severity or execution authorization.
    """

    model_config = ConfigDict(frozen=True)

    report_version: Literal["0.1.0"] = "0.1.0"

    provenance: QualityProvenance

    counts: ObservationCounts

    field_completeness: tuple[FieldCompleteness, ...]

    ingestion_diagnostics: ValidationResult

    assessment_diagnostics: ValidationResult = (
        ValidationResult()
    )

    @model_validator(mode="after")
    def validate_report(self) -> Self:

        fields = [
            entry.field
            for entry in self.field_completeness
        ]

        if len(fields) != len(set(fields)):

            raise ValueError(
                "Duplicate field completeness entries"
            )

        if set(fields) != set(CanonicalField):

            raise ValueError(
                "Completeness evidence must cover "
                "all canonical fields"
            )

        if any(
            entry.observation_count
            != self.counts.normalized_event_count
            for entry in self.field_completeness
        ):

            raise ValueError(
                "Field completeness denominator does not "
                "match the normalized observation count"
            )

        if not self.ingestion_diagnostics.is_valid:

            raise ValueError(
                "Quality reports require successful ingestion"
            )

        return self
