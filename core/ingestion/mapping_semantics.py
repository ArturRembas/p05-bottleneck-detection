"""Semantic compatibility checks for source-to-canonical mappings.

This module evaluates structurally validated mapping proposals
against parsed source observations. It does not establish trusted
human confirmation or ingestion authorization.
"""

from core.ingestion.event_normalizer import (
    CANONICAL_FIELDS,
    REQUIRED_FIELDS,
)
from core.ingestion.timestamp_normalizer import (
    TimestampNormalizationError,
    validate_declared_timezone,
)
from core.ingestion.timestamp_rules import (
    validate_timestamp_format,
)
from core.models.common import SelectorScope
from core.models.ingestion import RawEventLog
from core.models.mapping import EventLogMapping
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
    ValidationSeverity,
)


TIME_FIELDS = (
    "timestamp",
    "start_timestamp",
    "queue_entry",
)


def _available_selectors(
    raw_log: RawEventLog,
) -> dict[SelectorScope, set[str]]:
    """Collect available source names without interpreting values."""

    available = {
        SelectorScope.CSV_COLUMN:
            set(raw_log.csv_columns),

        SelectorScope.XES_TRACE_ATTRIBUTE:
            set(),

        SelectorScope.XES_EVENT_ATTRIBUTE:
            set(),
    }

    for record in raw_log.records:

        available[
            SelectorScope.XES_TRACE_ATTRIBUTE
        ].update(
            attribute.name
            for attribute in record.xes_trace_attributes
        )

        available[
            SelectorScope.XES_EVENT_ATTRIBUTE
        ].update(
            attribute.name
            for attribute in record.xes_event_attributes
        )

    return available


def validate_mapping_semantics(
    raw_log: RawEventLog,
    mapping: EventLogMapping,
) -> ValidationResult:
    """Evaluate V2 compatibility against a parsed source.

    Dataset-wide selector availability does not establish
    per-record value validity. The event normalizer performs
    the latter checks separately.
    """

    issues: list[ValidationIssue] = []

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

    # ---------------------------------------------------------
    # Source identity
    # ---------------------------------------------------------

    if raw_log.source_format != mapping.source_format:

        add_issue(
            "SOURCE_MAPPING_FORMAT_MISMATCH",
            "The parsed source format does not match the mapping.",
            ("source_format",),
        )

    if (
        raw_log.input_sha256.lower()
        != mapping.input_sha256.lower()
    ):

        add_issue(
            "SOURCE_MAPPING_HASH_MISMATCH",
            "The parsed source identity does not match the mapping.",
            ("input_sha256",),
        )

    if issues:

        return ValidationResult(
            issues=tuple(issues)
        )

    if raw_log.event_count == 0:

        add_issue(
            "SOURCE_HAS_NO_EVENTS",
            "The source has no observations for normalization.",
            ("records",),
        )

    # ---------------------------------------------------------
    # Source selector availability
    # ---------------------------------------------------------

    available = _available_selectors(raw_log)

    for field in CANONICAL_FIELDS:

        selector = getattr(
            mapping.field_mapping,
            field,
        )

        required = field in REQUIRED_FIELDS

        if selector is None:

            if required:

                add_issue(
                    "REQUIRED_SELECTOR_MISSING",
                    "A required field has no source selector.",
                    ("field_mapping", field),
                )

            continue

        if selector.name not in available[selector.scope]:

            add_issue(
                "SOURCE_SELECTOR_UNAVAILABLE",
                "The mapped selector is not available "
                "in the corresponding source scope.",
                ("field_mapping", field),
                blocking=required,
            )

    # ---------------------------------------------------------
    # Configuration validation independent of actual values
    # ---------------------------------------------------------

    def check_format(
        timestamp_format: str,
        location: tuple[str | int, ...],
    ) -> None:

        try:
            validate_timestamp_format(
                timestamp_format
            )

        except TimestampNormalizationError as exc:

            add_issue(
                exc.code,
                str(exc),
                location,
            )

    def check_timezone(
        source_timezone: str | None,
        location: tuple[str | int, ...],
    ) -> None:

        try:
            validate_declared_timezone(
                source_timezone
            )

        except TimestampNormalizationError as exc:

            add_issue(
                exc.code,
                str(exc),
                location,
            )

    check_format(
        mapping.transformations.timestamp_format,
        ("transformations", "timestamp_format"),
    )

    check_timezone(
        mapping.source_timezone,
        ("source_timezone",),
    )

    field_rules = (
        mapping.transformations.field_time_rules
    )

    if field_rules is not None:

        for field in TIME_FIELDS:

            rule = getattr(field_rules, field)

            if rule is None:
                continue

            location = (
                "transformations",
                "field_time_rules",
                field,
            )

            if getattr(mapping.field_mapping, field) is None:

                add_issue(
                    "UNUSED_TIMESTAMP_RULE",
                    "A field-specific timestamp rule has "
                    "no corresponding source selector.",
                    location,
                    blocking=False,
                )

            if rule.timestamp_format is not None:

                check_format(
                    rule.timestamp_format,
                    location + ("timestamp_format",),
                )

            if "source_timezone" in rule.model_fields_set:

                check_timezone(
                    rule.source_timezone,
                    location + ("source_timezone",),
                )

    return ValidationResult(
        issues=tuple(issues)
    )
