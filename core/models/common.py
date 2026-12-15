"""Shared domain types for the P05 canonical event-log contract.

Experimental implementation of the TASK-03 v0.1.0 baseline.
Independent of API, UI, process-mining and AI frameworks.
"""

from datetime import datetime, timedelta, timezone
from enum import StrEnum
import re
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
)


# ---------------------------------------------------------------------
# Contract version
# ---------------------------------------------------------------------

CANONICAL_SCHEMA_VERSION = "0.1.0"

SchemaVersion = Literal["0.1.0"]


# ---------------------------------------------------------------------
# Shared enumerations
# ---------------------------------------------------------------------

class SourceFormat(StrEnum):
    CSV = "csv"
    XES = "xes"


class TimestampSemantics(StrEnum):
    COMPLETION = "completion"
    START = "start"
    LIFECYCLE = "lifecycle"
    OTHER_OBSERVED = "other_observed"
    UNKNOWN = "unknown"


class Lifecycle(StrEnum):
    START = "start"
    COMPLETE = "complete"
    QUEUE_ENTRY = "queue_entry"
    OTHER = "other"
    UNKNOWN = "unknown"


class SelectorScope(StrEnum):
    CSV_COLUMN = "csv_column"
    XES_TRACE_ATTRIBUTE = "xes_trace_attribute"
    XES_EVENT_ATTRIBUTE = "xes_event_attribute"


class ApprovalStatus(StrEnum):
    PROPOSED = "proposed"
    REJECTED = "rejected"
    CONFIRMED = "confirmed"


# ---------------------------------------------------------------------
# String and identifier validation
# ---------------------------------------------------------------------

def validate_non_blank(value: str) -> str:
    """Reject blank strings without modifying valid source values."""

    if not value.strip():
        raise ValueError("Value must not be empty or whitespace-only")

    return value


NonBlankString = Annotated[
    StrictStr,
    AfterValidator(validate_non_blank),
]


def validate_sha256(value: str) -> str:
    """Validate SHA-256 representation, not source authenticity."""

    if re.fullmatch(r"[a-fA-F0-9]{64}", value) is None:
        raise ValueError(
            "SHA-256 must contain exactly 64 hexadecimal characters"
        )

    return value


SHA256Hex = Annotated[
    StrictStr,
    AfterValidator(validate_sha256),
]


# ---------------------------------------------------------------------
# Integer validation
# ---------------------------------------------------------------------

PositiveInteger = Annotated[
    StrictInt,
    Field(ge=1),
]

NonNegativeInteger = Annotated[
    StrictInt,
    Field(ge=0),
]


# ---------------------------------------------------------------------
# Canonical timestamp validation
# ---------------------------------------------------------------------

UTC_TIMESTAMP_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.(?P<fraction>[0-9]+))?"
    r"(?:Z|\+00:00)"
)


def validate_utc_timestamp(value: object) -> datetime:
    """Accept canonical UTC instants without implicit source conversion.

    Source timezone normalization belongs to ingestion.

    Reject fractional precision that cannot be represented losslessly
    by Python datetime.
    """

    # Reject end-of-day clock notation
    # independently of the Python datetime parser.
    if isinstance(value, str) and value[11:13] == "24":
        raise ValueError(
            "Canonical timestamps require hours between 00 and 23"
        )

    if isinstance(value, str):
        match = UTC_TIMESTAMP_PATTERN.fullmatch(value)

        if match is None:
            raise ValueError(
                "Canonical timestamp must be ISO 8601 UTC "
                "with Z or +00:00 suffix"
            )

        fraction = match.group("fraction") or ""

        if len(fraction) > 6 and any(
            digit != "0" for digit in fraction[6:]
        ):
            raise ValueError(
                "Timestamp precision exceeds supported "
                "microsecond resolution"
            )

        value = datetime.fromisoformat(value)

    elif not isinstance(value, datetime):
        raise ValueError(
            "Timestamp must be an ISO 8601 string or datetime"
        )

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware")

    if value.utcoffset() != timedelta(0):
        raise ValueError("Canonical timestamp must be UTC")

    return value.astimezone(timezone.utc)


UtcTimestamp = Annotated[
    datetime,
    BeforeValidator(validate_utc_timestamp),
]


# ---------------------------------------------------------------------
# Shared model configuration
# ---------------------------------------------------------------------

class DomainModel(BaseModel):
    """Common validation policy for P05 domain models."""

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
        validate_default=True,
        str_strip_whitespace=False,
    )
