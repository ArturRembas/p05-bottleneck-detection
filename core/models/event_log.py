"""Canonical event-log domain models for P05.

Based on the TASK-03 canonical schema v0.1.0.
These models represent validated observations, not inferred
activity occurrences or analytical results.
"""

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from core.models.common import (
    DomainModel,
    Lifecycle,
    NonBlankString,
    NonNegativeInteger,
    PositiveInteger,
    SHA256Hex,
    SchemaVersion,
    SourceFormat,
    TimestampSemantics,
    UtcTimestamp,
)


class CanonicalEvent(DomainModel):
    """One observed event in the canonical event log."""

    model_config = ConfigDict(frozen=True)

    # Required observation attributes.
    case_id: NonBlankString
    activity: NonBlankString
    timestamp: UtcTimestamp

    # Generated source provenance.
    source_event_index: NonNegativeInteger

    # Optional observation attributes.
    event_id: NonBlankString | None = None
    activity_instance_id: NonBlankString | None = None
    lifecycle: Lifecycle | None = None
    resource_id: NonBlankString | None = None
    start_timestamp: UtcTimestamp | None = None
    queue_entry: UtcTimestamp | None = None


class EventLogMetadata(DomainModel):
    """Metadata and provenance of a canonical event log."""

    model_config = ConfigDict(frozen=True)

    schema_version: SchemaVersion
    input_sha256: SHA256Hex
    source_format: SourceFormat
    case_notion: NonBlankString

    mapping_id: NonBlankString
    mapping_version: PositiveInteger

    timestamp_semantics: TimestampSemantics
    source_timezone: NonBlankString | None = None
    normalized_timezone: Literal["UTC"]

    quality_report_ref: NonBlankString


class CanonicalEventLog(DomainModel):
    """Canonical observations and dataset-level invariants."""

    model_config = ConfigDict(frozen=True)

    metadata: EventLogMetadata

    events: Annotated[
        tuple[CanonicalEvent, ...],
        Field(min_length=1),
    ]

    @model_validator(mode="after")
    def validate_unique_identifiers(self) -> Self:
        """Reject conflicting explicit event identifiers.

        Similar observations without explicit identifiers
        are preserved rather than deduplicated.
        """

        source_indices: set[int] = set()
        event_ids: set[str] = set()

        for event in self.events:
            index = event.source_event_index

            if index in source_indices:
                raise ValueError(
                    f"Duplicate source_event_index: {index}"
                )

            source_indices.add(index)

            if event.event_id is not None:
                if event.event_id in event_ids:
                    raise ValueError(
                        f"Duplicate event_id: {event.event_id!r}"
                    )

                event_ids.add(event.event_id)

        return self
