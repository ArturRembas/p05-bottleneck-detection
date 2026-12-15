"""Tests for explicit formats and effective timestamp rules."""

from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from core.ingestion.timestamp_normalizer import (
    TimestampNormalizationError,
)
from core.ingestion.timestamp_rules import (
    normalize_timestamp,
    normalize_mapped_timestamp,
    resolve_timestamp_rule,
)
from core.models.mapping import EventLogMapping


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples" / "event_logs"


@pytest.mark.parametrize(
    ("value", "fmt", "zone", "expected"),
    [
        (
            "01/10/2026 10:00:00",
            "%d/%m/%Y %H:%M:%S",
            "Europe/Rome",
            "2026-10-01T08:00:00Z",
        ),
        (
            "01/10/2026 10:00:00",
            "%m/%d/%Y %H:%M:%S",
            "Europe/Rome",
            "2026-01-10T09:00:00Z",
        ),
        (
            "20261001100000",
            "%Y%m%d%H%M%S",
            "Europe/Rome",
            "2026-10-01T08:00:00Z",
        ),
        (
            "2026-10-01 10:00:00",
            "%Y-%m-%d %H:%M:%S",
            "Europe/Rome",
            "2026-10-01T08:00:00Z",
        ),
        (
            "2026-10-01T10:00:00.123456000+02:00",
            "%Y-%m-%dT%H:%M:%S.%f%z",
            None,
            "2026-10-01T08:00:00.123456Z",
        ),
        (
            "2026-10-01 08:00:00,250+0000",
            "%Y-%m-%d %H:%M:%S,%f%z",
            None,
            "2026-10-01T08:00:00.250000Z",
        ),
        (
            "2026-10-01T08:00:00Z",
            "%Y-%m-%dT%H:%M:%S%z",
            None,
            "2026-10-01T08:00:00Z",
        ),
    ],
)
def test_explicit_numeric_formats(
    value,
    fmt,
    zone,
    expected,
):
    result = normalize_timestamp(
        value,
        timestamp_format=fmt,
        source_timezone=zone,
    )

    assert result == datetime.fromisoformat(expected)
    assert result.tzinfo is timezone.utc


@pytest.mark.parametrize(
    "fmt",
    [
        "iso8601",
        "ISO8601",
    ],
)
def test_iso8601_dispatch(fmt):

    result = normalize_timestamp(
        "2026-10-01T10:00:00+02:00",
        timestamp_format=fmt,
    )

    assert result == datetime.fromisoformat(
        "2026-10-01T08:00:00Z"
    )


@pytest.mark.parametrize(
    "fmt",
    [
        None,
        "",
        " " * 129,
        "%Y-%m-%d %H:%M",
        "%Y-%Y-%m-%d %H:%M:%S",
        "%y-%m-%d %H:%M:%S",
        "%Y-%b-%d %H:%M:%S",
        "%Y-%m-%d %I:%M:%S",
        "%Y-%m-%d %H:%M:%S %Z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%d %H:%M:%S%Q",
        "%Y-%m-%d %H:%M:%S%",
    ],
)
def test_unsupported_formats(fmt):

    with pytest.raises(TimestampNormalizationError) as exc:
        normalize_timestamp(
            "2026-10-01 10:00:00",
            timestamp_format=fmt,
            source_timezone="UTC",
        )

    assert exc.value.code == (
        "TIMESTAMP_FORMAT_UNSUPPORTED"
    )


@pytest.mark.parametrize(
    ("value", "fmt"),
    [
        (
            "2026-10-01T10:00:00",
            "%Y-%m-%d %H:%M:%S",
        ),
        (
            "2026-10-01 10:00:00",
            "%d/%m/%Y %H:%M:%S",
        ),
        (
            "2026-10-01 10:00:00 ",
            "%Y-%m-%d %H:%M:%S",
        ),
        (
            "2026-1-01 10:00:00",
            "%Y-%m-%d %H:%M:%S",
        ),
        (
            "2026-10-01 10:00:00",
            "%Y-%m-%d %H:%M:%S%z",
        ),
    ],
)
def test_declared_format_is_strictly_applied(value, fmt):

    with pytest.raises(TimestampNormalizationError) as exc:
        normalize_timestamp(
            value,
            timestamp_format=fmt,
            source_timezone="UTC",
        )

    assert exc.value.code == "TIMESTAMP_INVALID_FORMAT"


@pytest.mark.parametrize(
    "value",
    [None, "", 123],
)
def test_explicit_format_rejects_invalid_values(value):

    with pytest.raises(TimestampNormalizationError) as exc:
        normalize_timestamp(
            value,
            timestamp_format="%Y-%m-%d %H:%M:%S",
            source_timezone="UTC",
        )

    assert exc.value.code == "TIMESTAMP_INVALID_VALUE"


@pytest.mark.parametrize(
    ("value", "fmt", "zone", "expected_code"),
    [
        (
            "2026-10-01 24:00:00",
            "%Y-%m-%d %H:%M:%S",
            "UTC",
            "TIMESTAMP_INVALID_DATETIME",
        ),
        (
            "2026-02-30 10:00:00",
            "%Y-%m-%d %H:%M:%S",
            "UTC",
            "TIMESTAMP_INVALID_DATETIME",
        ),
        (
            "2026-10-01 10:00:00",
            "%Y-%m-%d %H:%M:%S",
            None,
            "SOURCE_TIMEZONE_REQUIRED",
        ),
        (
            "25/10/2026 02:30:00",
            "%d/%m/%Y %H:%M:%S",
            "Europe/Rome",
            "TIMESTAMP_AMBIGUOUS_LOCAL_TIME",
        ),
        (
            "29/03/2026 02:30:00",
            "%d/%m/%Y %H:%M:%S",
            "Europe/Rome",
            "TIMESTAMP_NONEXISTENT_LOCAL_TIME",
        ),
        (
            "2026-10-01T08:00:00.123456789Z",
            "%Y-%m-%dT%H:%M:%S.%f%z",
            None,
            "TIMESTAMP_PRECISION_UNSUPPORTED",
        ),
    ],
)
def test_explicit_formats_share_temporal_constraints(
    value,
    fmt,
    zone,
    expected_code,
):
    with pytest.raises(TimestampNormalizationError) as exc:
        normalize_timestamp(
            value,
            timestamp_format=fmt,
            source_timezone=zone,
        )

    assert exc.value.code == expected_code


# ---------------------------------------------------------------------
# Mapping-specific rule resolution
# ---------------------------------------------------------------------


@pytest.fixture
def mapping_payload():

    data = json.loads(
        (
            EXAMPLES / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    # Parsing tests do not represent trusted confirmation.
    data["approval"] = {"status": "proposed"}

    data["source_timezone"] = "Europe/Rome"

    data["transformations"]["timestamp_format"] = (
        "iso8601"
    )

    return data


@pytest.mark.parametrize(
    "field",
    [
        "timestamp",
        "start_timestamp",
        "queue_entry",
    ],
)
def test_missing_specific_rules_inherit(
    mapping_payload,
    field,
):
    mapping = EventLogMapping.model_validate(
        mapping_payload
    )

    rule = resolve_timestamp_rule(
        mapping,
        field,
    )

    assert rule.timestamp_format == "iso8601"
    assert rule.source_timezone == "Europe/Rome"


def test_specific_format_inherits_timezone(mapping_payload):

    mapping_payload["transformations"]["field_time_rules"] = {
        "start_timestamp": {
            "timestamp_format": "%d/%m/%Y %H:%M:%S",
        }
    }

    mapping = EventLogMapping.model_validate(
        mapping_payload
    )

    rule = resolve_timestamp_rule(
        mapping,
        "start_timestamp",
    )

    assert rule.timestamp_format == "%d/%m/%Y %H:%M:%S"
    assert rule.source_timezone == "Europe/Rome"

    result = normalize_mapped_timestamp(
        "01/10/2026 10:00:00",
        mapping=mapping,
        field="start_timestamp",
    )

    assert result == datetime.fromisoformat(
        "2026-10-01T08:00:00Z"
    )


def test_specific_timezone_inherits_format(mapping_payload):

    mapping_payload["transformations"]["field_time_rules"] = {
        "queue_entry": {
            "source_timezone": "UTC",
        }
    }

    mapping = EventLogMapping.model_validate(
        mapping_payload
    )

    rule = resolve_timestamp_rule(
        mapping,
        "queue_entry",
    )

    assert rule.timestamp_format == "iso8601"
    assert rule.source_timezone == "UTC"

    result = normalize_mapped_timestamp(
        "2026-10-01T10:00:00",
        mapping=mapping,
        field="queue_entry",
    )

    assert result == datetime.fromisoformat(
        "2026-10-01T10:00:00Z"
    )


def test_explicit_null_disables_timezone_fallback(
    mapping_payload,
):
    mapping_payload["transformations"]["field_time_rules"] = {
        "queue_entry": {
            "source_timezone": None,
        }
    }

    mapping = EventLogMapping.model_validate(
        mapping_payload
    )

    rule = resolve_timestamp_rule(
        mapping,
        "queue_entry",
    )

    assert rule.source_timezone is None

    with pytest.raises(TimestampNormalizationError) as exc:
        normalize_mapped_timestamp(
            "2026-10-01T10:00:00",
            mapping=mapping,
            field="queue_entry",
        )

    assert exc.value.code == "SOURCE_TIMEZONE_REQUIRED"


def test_explicit_offset_with_null_timezone(mapping_payload):

    mapping_payload["transformations"]["field_time_rules"] = {
        "queue_entry": {
            "source_timezone": None,
        }
    }

    mapping = EventLogMapping.model_validate(
        mapping_payload
    )

    result = normalize_mapped_timestamp(
        "2026-10-01T10:00:00+02:00",
        mapping=mapping,
        field="queue_entry",
    )

    assert result == datetime.fromisoformat(
        "2026-10-01T08:00:00Z"
    )


def test_field_override_does_not_change_other_fields(
    mapping_payload,
):
    mapping_payload["transformations"]["field_time_rules"] = {
        "start_timestamp": {
            "timestamp_format": "%d/%m/%Y %H:%M:%S",
            "source_timezone": "UTC",
        },
        "queue_entry": {
            "source_timezone": None,
        },
    }

    mapping = EventLogMapping.model_validate(
        mapping_payload
    )

    primary = normalize_mapped_timestamp(
        "2026-10-01T10:00:00",
        mapping=mapping,
        field="timestamp",
    )

    start = normalize_mapped_timestamp(
        "01/10/2026 08:00:00",
        mapping=mapping,
        field="start_timestamp",
    )

    queue = normalize_mapped_timestamp(
        "2026-10-01T08:00:00Z",
        mapping=mapping,
        field="queue_entry",
    )

    expected = datetime.fromisoformat(
        "2026-10-01T08:00:00Z"
    )

    assert primary == start == queue == expected


def test_invalid_timestamp_field(mapping_payload):

    mapping = EventLogMapping.model_validate(
        mapping_payload
    )

    with pytest.raises(TimestampNormalizationError) as exc:
        resolve_timestamp_rule(
            mapping,
            "resource_id",
        )

    assert exc.value.code == "TIMESTAMP_FIELD_UNSUPPORTED"
