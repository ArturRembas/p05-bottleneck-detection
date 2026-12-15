"""Deterministic timestamp normalization for P05.

Preserves observed instants without inferring temporal semantics.
Source timezone and parsing rules must be explicitly declared.
"""

from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class TimestampNormalizationError(ValueError):
    """Machine-readable timestamp normalization failure."""

    def __init__(
        self,
        code: str,
        message: str,
    ) -> None:
        super().__init__(message)
        self.code = code


ISO8601_PATTERN = re.compile(
    r"(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})"
    r"[T ]"
    r"(?P<time>[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.(?P<fraction>[0-9]+))?"
    r"(?P<offset>Z|[+-][0-9]{2}:?[0-9]{2})?"
)


def _normalize_fraction(fraction: str) -> str:
    """Preserve fractional precision without silent truncation."""

    if len(fraction) > 6:

        if any(digit != "0" for digit in fraction[6:]):
            raise TimestampNormalizationError(
                "TIMESTAMP_PRECISION_UNSUPPORTED",
                "Timestamp precision exceeds supported "
                "microsecond resolution.",
            )

    return fraction[:6]


def _normalize_offset(offset: str) -> str:
    """Validate the supported explicit UTC offset syntax."""

    if not offset or offset == "Z":
        return offset

    digits = offset[1:].replace(":", "")

    hours = int(digits[:2])
    minutes = int(digits[2:])

    if hours > 23 or minutes > 59:
        raise TimestampNormalizationError(
            "TIMESTAMP_INVALID_OFFSET",
            "The explicit UTC offset is invalid.",
        )

    if offset.startswith("-") and hours == 0 and minutes == 0:
        raise TimestampNormalizationError(
            "TIMESTAMP_OFFSET_UNSUPPORTED",
            "Negative zero UTC offset is not supported.",
        )

    return f"{offset[0]}{hours:02d}:{minutes:02d}"


def _parse_iso8601(value: str) -> datetime:
    """Parse the explicitly supported ISO 8601 subset."""

    if not isinstance(value, str) or not value.strip():
        raise TimestampNormalizationError(
            "TIMESTAMP_INVALID_VALUE",
            "A non-blank timestamp string is required.",
        )

    match = ISO8601_PATTERN.fullmatch(value)

    if match is None:
        raise TimestampNormalizationError(
            "TIMESTAMP_INVALID_FORMAT",
            "The timestamp does not match the supported "
            "ISO 8601 format.",
        )

    # Enforce the supported clock range independently
    # of datetime.fromisoformat() version-specific behavior.
    hours, minutes, seconds = map(
        int, match.group("time").split(":")
    )

    if hours > 23 or minutes > 59 or seconds > 59:
        raise TimestampNormalizationError(
            "TIMESTAMP_INVALID_DATETIME",
            "The timestamp contains an invalid clock value.",
        )

    fraction = _normalize_fraction(
        match.group("fraction") or ""
    )

    offset = _normalize_offset(
        match.group("offset") or ""
    )

    normalized_text = (
        f"{match.group('date')}T{match.group('time')}"
    )

    if fraction:
        normalized_text += f".{fraction}"

    normalized_text += offset

    try:
        return datetime.fromisoformat(normalized_text)

    except ValueError as exc:
        raise TimestampNormalizationError(
            "TIMESTAMP_INVALID_DATETIME",
            "The timestamp contains an invalid date or time.",
        ) from exc


def _resolve_timezone(name: str | None) -> ZoneInfo:
    """Resolve an explicitly declared timezone."""

    if name is None or name == "":
        raise TimestampNormalizationError(
            "SOURCE_TIMEZONE_REQUIRED",
            "A source timezone is required for offset-free timestamps.",
        )

    if not isinstance(name, str):
        raise TimestampNormalizationError(
            "SOURCE_TIMEZONE_INVALID",
            "The declared source timezone is invalid.",
        )

    # Reject machine-specific or alternative timezone databases.
    if (
        name in {"localtime", "posixrules"}
        or name.startswith(("posix/", "right/"))
    ):
        raise TimestampNormalizationError(
            "SOURCE_TIMEZONE_INVALID",
            "The declared source timezone is not supported.",
        )

    try:
        return ZoneInfo(name)

    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise TimestampNormalizationError(
            "SOURCE_TIMEZONE_INVALID",
            "The declared source timezone is unavailable or invalid.",
        ) from exc


def _localize_naive(
    timestamp: datetime,
    source_timezone: str | None,
) -> datetime:
    """Resolve a local timestamp without guessing DST ambiguity."""

    zone = _resolve_timezone(source_timezone)

    candidates: set[datetime] = set()

    for fold in (0, 1):

        localized = timestamp.replace(
            tzinfo=zone,
            fold=fold,
        )

        utc_candidate = localized.astimezone(
            timezone.utc
        )

        round_trip = utc_candidate.astimezone(
            zone
        ).replace(tzinfo=None)

        if round_trip == timestamp:
            candidates.add(utc_candidate)

    if not candidates:
        raise TimestampNormalizationError(
            "TIMESTAMP_NONEXISTENT_LOCAL_TIME",
            "The local timestamp does not exist in "
            "the declared timezone.",
        )

    if len(candidates) > 1:
        raise TimestampNormalizationError(
            "TIMESTAMP_AMBIGUOUS_LOCAL_TIME",
            "The local timestamp identifies multiple "
            "possible UTC instants.",
        )

    return next(iter(candidates))


def normalize_iso8601(
    value: str,
    *,
    source_timezone: str | None = None,
) -> datetime:
    """Convert a supported source timestamp to a UTC instant.

    Explicit source offsets take precedence over the fallback
    timezone. Offset-free timestamps require a declared timezone.
    """

    timestamp = _parse_iso8601(value)

    try:

        if timestamp.tzinfo is not None:
            return timestamp.astimezone(
                timezone.utc
            )

        return _localize_naive(
            timestamp,
            source_timezone,
        )

    except OverflowError as exc:
        raise TimestampNormalizationError(
            "TIMESTAMP_UTC_RANGE_ERROR",
            "The normalized instant exceeds the supported "
            "datetime range.",
        ) from exc


def validate_declared_timezone(
    source_timezone: str | None,
) -> None:
    """Validate a declared fallback timezone without parsing a value.

    None is permitted: offset-bearing timestamps do not
    require a fallback timezone.
    """

    if source_timezone is not None:
        _resolve_timezone(source_timezone)
