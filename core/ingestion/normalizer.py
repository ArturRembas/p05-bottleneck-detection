"""Deterministic construction of candidate canonical event logs.

This component validates and normalizes complete source logs.
It does not establish trusted confirmation, authorization,
persistent quality evidence or analytical readiness.
"""

from datetime import datetime
from typing import Self

from pydantic import ConfigDict, model_validator

from core.ingestion.duplicate_detection import (
    detect_potential_duplicates,
)
from core.ingestion.event_normalizer import normalize_event
from core.ingestion.mapping_semantics import (
    validate_mapping_semantics,
)
from core.models.common import (
    DomainModel,
    NonNegativeInteger,
    SourceFormat,
)
from core.models.event_log import (
    CanonicalEvent,
    CanonicalEventLog,
    EventLogMetadata,
)
from core.models.ingestion import RawEventLog
from core.models.mapping import EventLogMapping
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
    ValidationSeverity,
)


class LogNormalizationResult(DomainModel):
    """Atomic log normalization result and diagnostic evidence."""

    model_config = ConfigDict(frozen=True)

    source_event_count: NonNegativeInteger

    canonical_log: CanonicalEventLog | None = None

    diagnostics: ValidationResult

    @property
    def is_valid(self) -> bool:

        return (
            self.canonical_log is not None
            and self.diagnostics.is_valid
        )

    @property
    def normalized_event_count(self) -> int:

        if self.canonical_log is None:
            return 0

        return len(self.canonical_log.events)

    @model_validator(mode="after")
    def validate_consistency(self) -> Self:

        if self.canonical_log is None:

            if self.diagnostics.is_valid:
                raise ValueError(
                    "Missing canonical log requires "
                    "a blocking diagnostic"
                )

        else:

            if not self.diagnostics.is_valid:
                raise ValueError(
                    "Blocking diagnostics cannot accompany "
                    "a canonical log"
                )

            if (
                len(self.canonical_log.events)
                != self.source_event_count
            ):
                raise ValueError(
                    "Normalization must preserve all observations"
                )

        return self


def normalize_log(
    raw_log: RawEventLog,
    mapping: EventLogMapping,
    *,
    quality_report_ref: str,
) -> LogNormalizationResult:
    """Construct a complete candidate canonical event log.

    The caller must enforce trusted confirmation and
    ingestion authorization before final ingestion.

    The quality report reference is supplied by the caller.
    This component does not persist a quality report.
    """

    semantic_result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    issues = list(semantic_result.issues)

    def add_issue(
        code: str,
        message: str,
        location: tuple[str | int, ...],
        *,
        blocking: bool = True,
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
                location=location,
            )
        )

    def failure() -> LogNormalizationResult:

        return LogNormalizationResult(
            source_event_count=raw_log.event_count,
            diagnostics=ValidationResult(
                issues=tuple(issues)
            ),
        )

    if (
        not isinstance(quality_report_ref, str)
        or not quality_report_ref.strip()
    ):

        add_issue(
            "QUALITY_REPORT_REFERENCE_REQUIRED",
            "A non-blank quality report reference is required.",
            ("metadata", "quality_report_ref"),
        )

    if any(
        issue.severity == ValidationSeverity.ERROR
        for issue in issues
    ):
        return failure()

    # ---------------------------------------------------------
    # Normalize every source observation.
    # ---------------------------------------------------------

    events: list[CanonicalEvent] = []

    for record in raw_log.records:

        result = normalize_event(
            record,
            mapping,
        )

        issues.extend(result.diagnostics.issues)

        if result.is_valid:
            events.append(result.event)

    # No partial canonical log may be returned.

    if any(
        issue.severity == ValidationSeverity.ERROR
        for issue in issues
    ):
        return failure()

    # ---------------------------------------------------------
    # Dataset-wide identity and ordering checks.
    # ---------------------------------------------------------

    seen_event_ids: set[str] = set()

    duplicate_result = detect_potential_duplicates(events)

    duplicate_warning_indices = set(
        duplicate_result.warning_indices
    )

    seen_case_timestamps: set[
        tuple[str, datetime]
    ] = set()

    previous_case_timestamps: dict[
        str, datetime
    ] = {}

    trace_by_case: dict[str, int] = {}

    for event in events:

        index = event.source_event_index

        location = ("records", index)

        record = raw_log.records[index]

        # Authoritative event identity.

        if event.event_id is not None:

            if event.event_id in seen_event_ids:

                add_issue(
                    "DUPLICATE_EVENT_ID",
                    "A mapped event identifier is repeated.",
                    location + ("event_id",),
                )

            seen_event_ids.add(event.event_id)

        if index in duplicate_warning_indices:

            add_issue(
                "POTENTIAL_DUPLICATE_OBSERVATION",
                "Multiple observations have matching canonical "
                "values and at least one lacks authoritative "
                "event identity.",
                location,
                blocking=False,
            )

        # Prevent unintended merging of separate XES traces.

        if raw_log.source_format == SourceFormat.XES:

            trace_index = record.source_trace_index

            if event.case_id in trace_by_case:

                if trace_by_case[event.case_id] != trace_index:

                    add_issue(
                        "XES_CASE_ID_COLLISION",
                        "Distinct source traces resolve to "
                        "the same canonical case identifier.",
                        location + ("case_id",),
                    )

            else:

                trace_by_case[event.case_id] = trace_index

        # Technical ordering evidence.

        previous_timestamp = previous_case_timestamps.get(
            event.case_id
        )

        if (
            previous_timestamp is not None
            and event.timestamp < previous_timestamp
        ):

            add_issue(
                "SOURCE_EVENTS_OUT_OF_ORDER",
                "Source observations are not chronologically "
                "ordered within the case.",
                location + ("timestamp",),
                blocking=False,
            )

        previous_case_timestamps[event.case_id] = (
            event.timestamp
        )

        time_key = (
            event.case_id,
            event.timestamp,
        )

        if time_key in seen_case_timestamps:

            add_issue(
                "TIMESTAMP_ORDER_AMBIGUITY",
                "Equal timestamps within a case require a "
                "technical tie-breaker, not causal ordering.",
                location + ("timestamp",),
                blocking=False,
            )

        seen_case_timestamps.add(time_key)

    if any(
        issue.severity == ValidationSeverity.ERROR
        for issue in issues
    ):
        return failure()

    # ---------------------------------------------------------
    # Reproducible canonical ordering.
    # ---------------------------------------------------------

    ordered_events = tuple(
        sorted(
            events,
            key=lambda event: (
                event.case_id,
                event.timestamp,
                event.source_event_index,
            ),
        )
    )

    # ---------------------------------------------------------
    # Canonical metadata and provenance.
    # ---------------------------------------------------------

    metadata_values = {
        "schema_version": mapping.schema_version,
        "input_sha256": raw_log.input_sha256,
        "source_format": raw_log.source_format,
        "case_notion": mapping.case_notion,
        "mapping_id": mapping.mapping_id,
        "mapping_version": mapping.mapping_version,
        "timestamp_semantics": mapping.timestamp_semantics,
        "normalized_timezone": "UTC",
        "quality_report_ref": quality_report_ref,
    }

    if "source_timezone" in mapping.model_fields_set:

        metadata_values["source_timezone"] = (
            mapping.source_timezone
        )

    metadata = EventLogMetadata.model_validate(
        metadata_values
    )

    canonical_log = CanonicalEventLog(
        metadata=metadata,
        events=ordered_events,
    )

    return LogNormalizationResult(
        source_event_count=raw_log.event_count,
        canonical_log=canonical_log,
        diagnostics=ValidationResult(
            issues=tuple(issues)
        ),
    )
