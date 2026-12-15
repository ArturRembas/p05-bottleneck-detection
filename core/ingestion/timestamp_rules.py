"""Explicit timestamp formats and mapping-specific time rules.

Only deterministic numeric formats are supported.
No temporal meaning or mapping approval is inferred here.
"""

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal

from core.ingestion.timestamp_normalizer import (
    TimestampNormalizationError,
    normalize_iso8601,
)
from core.models.mapping import EventLogMapping


TimestampField = Literal[
    "timestamp",
    "start_timestamp",
    "queue_entry",
]


SUPPORTED_FIELDS = frozenset({
    "timestamp",
    "start_timestamp",
    "queue_entry",
})


MAX_FORMAT_LENGTH = 128


DIRECTIVES = {
    "Y": r"[0-9]{4}",
    "m": r"[0-9]{2}",
    "d": r"[0-9]{2}",
    "H": r"[0-9]{2}",
    "M": r"[0-9]{2}",
    "S": r"[0-9]{2}",
    "f": r"[0-9]+",
    "z": r"Z|[+-][0-9]{2}:?[0-9]{2}",
}


REQUIRED_DIRECTIVES = frozenset({
    "Y", "m", "d", "H", "M", "S",
})


ALLOWED_LITERALS = frozenset(" -/:.,T_")


@dataclass(frozen=True, slots=True)
class TimestampRule:
    """Effective parsing rule for one canonical timestamp field."""

    timestamp_format: str
    source_timezone: str | None


def _unsupported_format() -> TimestampNormalizationError:
    return TimestampNormalizationError(
        "TIMESTAMP_FORMAT_UNSUPPORTED",
        "The declared timestamp format is not supported.",
    )


def _compile_explicit_format(
    timestamp_format: str,
) -> re.Pattern[str]:
    """Compile the supported numeric format subset.

    Each component may appear only once. All date and clock
    components must be explicitly present.
    """

    if (
        not isinstance(timestamp_format, str)
        or not timestamp_format
        or len(timestamp_format) > MAX_FORMAT_LENGTH
    ):
        raise _unsupported_format()

    parts: list[str] = []
    used: set[str] = set()

    position = 0

    while position < len(timestamp_format):

        char = timestamp_format[position]

        if char == "%":

            position += 1

            if position >= len(timestamp_format):
                raise _unsupported_format()

            directive = timestamp_format[position]

            if directive not in DIRECTIVES:
                raise _unsupported_format()

            if directive in used:
                raise _unsupported_format()

            used.add(directive)

            parts.append(
                f"(?P<{directive}>{DIRECTIVES[directive]})"
            )

        else:

            if char not in ALLOWED_LITERALS:
                raise _unsupported_format()

            parts.append(re.escape(char))

        position += 1

    if not REQUIRED_DIRECTIVES.issubset(used):
        raise _unsupported_format()

    return re.compile("".join(parts))


def normalize_timestamp(
    value: str,
    *,
    timestamp_format: str,
    source_timezone: str | None = None,
) -> datetime:
    """Normalize a timestamp using only its declared format."""

    if (
        isinstance(timestamp_format, str)
        and timestamp_format.lower() == "iso8601"
    ):
        return normalize_iso8601(
            value,
            source_timezone=source_timezone,
        )

    pattern = _compile_explicit_format(timestamp_format)

    if not isinstance(value, str) or not value.strip():
        raise TimestampNormalizationError(
            "TIMESTAMP_INVALID_VALUE",
            "A non-blank timestamp string is required.",
        )

    match = pattern.fullmatch(value)

    if match is None:
        raise TimestampNormalizationError(
            "TIMESTAMP_INVALID_FORMAT",
            "The timestamp does not match the declared format.",
        )

    components = match.groupdict()

    iso_value = (
        f"{components['Y']}-{components['m']}-{components['d']}"
        f"T{components['H']}:{components['M']}:{components['S']}"
    )

    fraction = components.get("f")

    if fraction is not None:
        iso_value += f".{fraction}"

    offset = components.get("z")

    if offset is not None:
        iso_value += offset

    # Reuse the same precision, clock, UTC and DST rules.
    return normalize_iso8601(
        iso_value,
        source_timezone=source_timezone,
    )


def resolve_timestamp_rule(
    mapping: EventLogMapping,
    field: TimestampField,
) -> TimestampRule:
    """Resolve general and field-specific mapping rules.

    An omitted timezone inherits the general setting.
    An explicitly null timezone disables the fallback.
    """

    if field not in SUPPORTED_FIELDS:
        raise TimestampNormalizationError(
            "TIMESTAMP_FIELD_UNSUPPORTED",
            "The requested field is not a canonical timestamp.",
        )

    timestamp_format = (
        mapping.transformations.timestamp_format
    )

    source_timezone = mapping.source_timezone

    field_rules = (
        mapping.transformations.field_time_rules
    )

    if field_rules is not None:

        specific_rule = getattr(field_rules, field)

        if specific_rule is not None:

            if specific_rule.timestamp_format is not None:
                timestamp_format = (
                    specific_rule.timestamp_format
                )

            if "source_timezone" in specific_rule.model_fields_set:
                source_timezone = (
                    specific_rule.source_timezone
                )

    return TimestampRule(
        timestamp_format=timestamp_format,
        source_timezone=source_timezone,
    )


def normalize_mapped_timestamp(
    value: str,
    *,
    mapping: EventLogMapping,
    field: TimestampField,
) -> datetime:
    """Normalize a source value using the effective field rule.

    This operation does not verify mapping confirmation
    or authorize final ingestion.
    """

    rule = resolve_timestamp_rule(
        mapping,
        field,
    )

    return normalize_timestamp(
        value,
        timestamp_format=rule.timestamp_format,
        source_timezone=rule.source_timezone,
    )


def validate_timestamp_format(
    timestamp_format: str,
) -> None:
    """Validate format support independently of source values."""

    if (
        isinstance(timestamp_format, str)
        and timestamp_format.lower() == "iso8601"
    ):
        return

    _compile_explicit_format(timestamp_format)
