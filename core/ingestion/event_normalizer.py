"""Deterministic normalization of individual source observations.

This module applies mapping rules without performing occurrence
correlation, interval calculation or ingestion authorization.
"""

from typing import Self

from pydantic import ConfigDict, model_validator

from core.ingestion.timestamp_normalizer import (
    TimestampNormalizationError,
)
from core.ingestion.timestamp_rules import (
    normalize_mapped_timestamp,
)
from core.ingestion.value_normalizer import (
    ValueNormalizationError,
    normalize_lifecycle,
    normalize_text,
)
from core.models.common import (
    DomainModel,
    SourceFormat,
)
from core.models.event_log import CanonicalEvent
from core.models.ingestion import (
    RawEventRecord,
    XesAttributeType,
)
from core.models.mapping import EventLogMapping
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
    ValidationSeverity,
)


REQUIRED_FIELDS = frozenset({
    "case_id",
    "activity",
    "timestamp",
})


CANONICAL_FIELDS = (
    "case_id",
    "activity",
    "timestamp",
    "event_id",
    "activity_instance_id",
    "resource_id",
    "lifecycle",
    "start_timestamp",
    "queue_entry",
)


TIMESTAMP_FIELDS = frozenset({
    "timestamp",
    "start_timestamp",
    "queue_entry",
})


IDENTIFIER_TYPES = frozenset({
    XesAttributeType.STRING,
    XesAttributeType.ID,
})


XES_FIELD_TYPES = {
    "case_id": IDENTIFIER_TYPES,
    "event_id": IDENTIFIER_TYPES,
    "activity_instance_id": IDENTIFIER_TYPES,
    "resource_id": IDENTIFIER_TYPES,

    "activity": frozenset({
        XesAttributeType.STRING,
    }),

    "lifecycle": frozenset({
        XesAttributeType.STRING,
    }),

    "timestamp": frozenset({
        XesAttributeType.DATE,
        XesAttributeType.STRING,
    }),

    "start_timestamp": frozenset({
        XesAttributeType.DATE,
        XesAttributeType.STRING,
    }),

    "queue_entry": frozenset({
        XesAttributeType.DATE,
        XesAttributeType.STRING,
    }),
}


CONFIGURATION_ERROR_CODES = frozenset({
    "TIMESTAMP_FORMAT_UNSUPPORTED",
    "SOURCE_TIMEZONE_INVALID",
    "TIMESTAMP_FIELD_UNSUPPORTED",
    "INVALID_LIFECYCLE_TARGET",
})


class EventNormalizationResult(DomainModel):
    """Normalized observation and associated diagnostics."""

    model_config = ConfigDict(frozen=True)

    event: CanonicalEvent | None = None

    diagnostics: ValidationResult

    @property
    def is_valid(self) -> bool:
        return (
            self.event is not None
            and self.diagnostics.is_valid
        )

    @model_validator(mode="after")
    def validate_consistency(self) -> Self:

        if self.event is None and self.diagnostics.is_valid:
            raise ValueError(
                "Missing event requires a blocking diagnostic"
            )

        if self.event is not None and not self.diagnostics.is_valid:
            raise ValueError(
                "Blocking diagnostics cannot accompany an event"
            )

        return self


def normalize_event(
    record: RawEventRecord,
    mapping: EventLogMapping,
) -> EventNormalizationResult:
    """Apply declarative mapping rules to one source record.

    The caller must enforce trusted confirmation and any
    separate ingestion authorization before final ingestion.
    """

    issues: list[ValidationIssue] = []

    values = {
        "source_event_index": record.source_event_index,
    }

    def add_issue(
        field: str,
        code: str,
        message: str,
        *,
        blocking: bool,
    ) -> None:

        issues.append(
            ValidationIssue(
                code=code,
                message=message,
                severity=(
                    ValidationSeverity.ERROR
                    if blocking
                    else ValidationSeverity.WARNING
                ),
                location=(
                    "records",
                    record.source_event_index,
                    field,
                ),
            )
        )

    actual_format = (
        SourceFormat.CSV
        if record.source_trace_index is None
        else SourceFormat.XES
    )

    if actual_format != mapping.source_format:

        add_issue(
            "source_format",
            "SOURCE_MAPPING_FORMAT_MISMATCH",
            "The source record does not match the mapping format.",
            blocking=True,
        )

        return EventNormalizationResult(
            diagnostics=ValidationResult(
                issues=tuple(issues)
            ),
        )

    markers = (
        mapping.transformations.additional_null_markers
    )

    for field in CANONICAL_FIELDS:

        required = field in REQUIRED_FIELDS

        selector = getattr(
            mapping.field_mapping,
            field,
        )

        if selector is None:

            if required:
                add_issue(
                    field,
                    "REQUIRED_SELECTOR_MISSING",
                    "A required field has no source selector.",
                    blocking=True,
                )

            continue

        attribute = record.select(selector)

        if attribute is None:

            add_issue(
                field,
                "SOURCE_ATTRIBUTE_MISSING",
                "The mapped source attribute is absent.",
                blocking=required,
            )

            if not required:
                values[field] = None

            continue

        try:

            text = normalize_text(
                attribute.value,
                additional_null_markers=markers,
            )

            if text is None:

                add_issue(
                    field,
                    "SOURCE_VALUE_MISSING",
                    "The mapped source value is missing.",
                    blocking=required,
                )

                if not required:
                    values[field] = None

                continue

            if (
                actual_format == SourceFormat.XES
                and attribute.xes_type not in XES_FIELD_TYPES[field]
            ):

                add_issue(
                    field,
                    "XES_ATTRIBUTE_TYPE_UNSUPPORTED",
                    "The XES attribute type is not supported "
                    "for this canonical field.",
                    blocking=required,
                )

                if not required:
                    values[field] = None

                continue

            if field in TIMESTAMP_FIELDS:

                values[field] = normalize_mapped_timestamp(
                    text,
                    mapping=mapping,
                    field=field,
                )

            elif field == "lifecycle":

                lifecycle = normalize_lifecycle(
                    text,
                    lifecycle_mapping=(
                        mapping.transformations.lifecycle_mapping
                    ),
                )

                values[field] = lifecycle.value

                if lifecycle.status == "unmapped":

                    add_issue(
                        field,
                        "LIFECYCLE_UNMAPPED",
                        "The source lifecycle has no declared mapping.",
                        blocking=False,
                    )

            else:

                values[field] = text

        except (
            TimestampNormalizationError,
            ValueNormalizationError,
        ) as exc:

            blocking = (
                required
                or exc.code in CONFIGURATION_ERROR_CODES
            )

            add_issue(
                field,
                exc.code,
                str(exc),
                blocking=blocking,
            )

            if not blocking:
                values[field] = None

    diagnostics = ValidationResult(
        issues=tuple(issues)
    )

    if not diagnostics.is_valid:
        return EventNormalizationResult(
            diagnostics=diagnostics,
        )

    event = CanonicalEvent.model_validate(values)

    return EventNormalizationResult(
        event=event,
        diagnostics=diagnostics,
    )
