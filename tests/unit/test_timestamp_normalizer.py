"""Tests for deterministic source timestamp normalization."""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from core.ingestion.csv_reader import CsvReader
from core.ingestion.timestamp_normalizer import (
    TimestampNormalizationError,
    normalize_iso8601,
)
from core.models.mapping import (
    CsvParsingSettings,
    FieldSelector,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples" / "event_logs"


def assert_error(
    value,
    expected_code,
    *,
    source_timezone=None,
):
    with pytest.raises(
        TimestampNormalizationError
    ) as exc:

        normalize_iso8601(
            value,
            source_timezone=source_timezone,
        )

    assert exc.value.code == expected_code


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "2026-10-01T08:00:00Z",
            "2026-10-01T08:00:00Z",
        ),
        (
            "2026-10-01T10:00:00+02:00",
            "2026-10-01T08:00:00Z",
        ),
        (
            "2026-10-01T10:00:00+0200",
            "2026-10-01T08:00:00Z",
        ),
        (
            "2026-10-01T05:00:00-03:00",
            "2026-10-01T08:00:00Z",
        ),
        (
            "2026-10-01T13:30:00+05:30",
            "2026-10-01T08:00:00Z",
        ),
        (
            "2026-10-01T08:00:00+00:00",
            "2026-10-01T08:00:00Z",
        ),
        (
            "2026-10-01 10:00:00+02:00",
            "2026-10-01T08:00:00Z",
        ),
        (
            "2026-10-01T00:30:00+02:00",
            "2026-09-30T22:30:00Z",
        ),
        (
            "2026-12-31T23:30:00-02:00",
            "2027-01-01T01:30:00Z",
        ),
    ],
)
def test_explicit_offset_normalization(source, expected):

    result = normalize_iso8601(source)

    assert result == datetime.fromisoformat(expected)

    assert result.tzinfo is timezone.utc


@pytest.mark.parametrize(
    ("source", "zone", "expected"),
    [
        (
            "2026-10-01T10:00:00",
            "Europe/Rome",
            "2026-10-01T08:00:00Z",
        ),
        (
            "2026-01-15T10:00:00",
            "Europe/Rome",
            "2026-01-15T09:00:00Z",
        ),
        (
            "2026-10-01T10:00:00",
            "UTC",
            "2026-10-01T10:00:00Z",
        ),
        (
            "2026-10-01T10:00:00",
            "Asia/Kolkata",
            "2026-10-01T04:30:00Z",
        ),
    ],
)
def test_declared_timezone_normalization(
    source,
    zone,
    expected,
):
    result = normalize_iso8601(
        source,
        source_timezone=zone,
    )

    assert result == datetime.fromisoformat(expected)


def test_explicit_offset_takes_precedence():

    result = normalize_iso8601(
        "2026-01-15T10:00:00+02:00",
        source_timezone="Europe/Rome",
    )

    assert result == datetime.fromisoformat(
        "2026-01-15T08:00:00Z"
    )


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "   ",
        1790841600,
        datetime(2026, 10, 1, 8),
    ],
)
def test_invalid_input_values(value):

    assert_error(
        value,
        "TIMESTAMP_INVALID_VALUE",
    )


@pytest.mark.parametrize(
    "value",
    [
        "01/10/2026 10:00:00",
        "2026-10-01",
        "2026-10-01T10:00",
        "2026-10-01T10:00:00z",
        " 2026-10-01T10:00:00Z",
        "2026-10-01T10:00:00Z ",
        "2026-10-01T10:00:00+02",
    ],
)
def test_unsupported_iso8601_representations(value):

    assert_error(
        value,
        "TIMESTAMP_INVALID_FORMAT",
    )


@pytest.mark.parametrize(
    "value",
    [
        "2026-02-29T08:00:00Z",
        "2026-02-30T08:00:00Z",
        "2026-13-01T08:00:00Z",
        "2026-10-01T24:00:00Z",
        "2026-10-01T08:60:00Z",
        "2026-10-01T08:00:60Z",
        "0000-10-01T08:00:00Z",
    ],
)
def test_invalid_calendar_or_clock_values(value):

    assert_error(
        value,
        "TIMESTAMP_INVALID_DATETIME",
    )


@pytest.mark.parametrize(
    "value",
    [
        "2026-10-01T08:00:00+24:00",
        "2026-10-01T08:00:00+01:60",
        "2026-10-01T08:00:00-0199",
    ],
)
def test_invalid_offsets(value):

    assert_error(
        value,
        "TIMESTAMP_INVALID_OFFSET",
    )


def test_negative_zero_offset_is_unsupported():

    assert_error(
        "2026-10-01T08:00:00-00:00",
        "TIMESTAMP_OFFSET_UNSUPPORTED",
    )


@pytest.mark.parametrize(
    ("fraction", "expected"),
    [
        ("1", 100000),
        ("001", 1000),
        ("123456", 123456),
        ("123456000", 123456),
        ("000000000", 0),
    ],
)
def test_supported_fractional_precision(
    fraction,
    expected,
):
    result = normalize_iso8601(
        f"2026-10-01T08:00:00.{fraction}Z"
    )

    assert result.microsecond == expected


@pytest.mark.parametrize(
    "fraction",
    ["123456789", "000000001"],
)
def test_lossy_fractional_precision_is_rejected(fraction):

    assert_error(
        f"2026-10-01T08:00:00.{fraction}Z",
        "TIMESTAMP_PRECISION_UNSUPPORTED",
    )


@pytest.mark.parametrize(
    "zone",
    [None, ""],
)
def test_naive_timestamp_requires_timezone(zone):

    assert_error(
        "2026-10-01T10:00:00",
        "SOURCE_TIMEZONE_REQUIRED",
        source_timezone=zone,
    )


@pytest.mark.parametrize(
    "zone",
    [
        "Invalid/Timezone",
        "+02:00",
        "localtime",
        "posixrules",
        "posix/Europe/Rome",
        "right/Europe/Rome",
        "/etc/localtime",
        123,
    ],
)
def test_invalid_timezone(zone):

    assert_error(
        "2026-10-01T10:00:00",
        "SOURCE_TIMEZONE_INVALID",
        source_timezone=zone,
    )


def test_dst_ambiguous_local_time():

    assert_error(
        "2026-10-25T02:30:00",
        "TIMESTAMP_AMBIGUOUS_LOCAL_TIME",
        source_timezone="Europe/Rome",
    )


def test_dst_nonexistent_local_time():

    assert_error(
        "2026-03-29T02:30:00",
        "TIMESTAMP_NONEXISTENT_LOCAL_TIME",
        source_timezone="Europe/Rome",
    )


def test_explicit_offsets_disambiguate_dst():

    first = normalize_iso8601(
        "2026-10-25T02:30:00+02:00"
    )

    second = normalize_iso8601(
        "2026-10-25T02:30:00+01:00"
    )

    assert (second - first).total_seconds() == 3600


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "2026-03-29T01:59:59",
            "2026-03-29T00:59:59Z",
        ),
        (
            "2026-03-29T03:00:00",
            "2026-03-29T01:00:00Z",
        ),
        (
            "2026-10-25T01:59:59",
            "2026-10-24T23:59:59Z",
        ),
        (
            "2026-10-25T03:00:00",
            "2026-10-25T02:00:00Z",
        ),
    ],
)
def test_dst_transition_boundaries(source, expected):

    result = normalize_iso8601(
        source,
        source_timezone="Europe/Rome",
    )

    assert result == datetime.fromisoformat(expected)


@pytest.mark.parametrize(
    "value",
    [
        "0001-01-01T00:00:00+01:00",
        "9999-12-31T23:59:59-01:00",
    ],
)
def test_utc_range_overflow(value):

    assert_error(
        value,
        "TIMESTAMP_UTC_RANGE_ERROR",
    )


# ---------------------------------------------------------------------
# Integration with original CSV fixtures
# ---------------------------------------------------------------------

def read_fixture_timestamps(filename):

    source = (
        EXAMPLES / "validation" / filename
    ).read_bytes()

    settings = CsvParsingSettings(
        encoding="utf-8",
        delimiter=",",
        quotechar='"',
        header=True,
    )

    result = CsvReader().read(
        source,
        csv_settings=settings,
    )

    assert result.is_readable

    selector = FieldSelector(
        scope="csv_column",
        name="timestamp",
    )

    return [
        record.select(selector).value
        for record in result.raw_log.records
    ]


@pytest.mark.parametrize(
    ("filename", "zone", "expected_code"),
    [
        (
            "vc07_naive.csv",
            None,
            "SOURCE_TIMEZONE_REQUIRED",
        ),
        (
            "vc07_dst_ambiguous.csv",
            "Europe/Rome",
            "TIMESTAMP_AMBIGUOUS_LOCAL_TIME",
        ),
        (
            "vc07_dst_nonexistent.csv",
            "Europe/Rome",
            "TIMESTAMP_NONEXISTENT_LOCAL_TIME",
        ),
    ],
)
def test_original_vc07_fixtures(
    filename,
    zone,
    expected_code,
):
    timestamps = read_fixture_timestamps(
        filename
    )

    assert len(timestamps) == 1

    assert_error(
        timestamps[0],
        expected_code,
        source_timezone=zone,
    )


def test_original_vc08_equal_instants():

    timestamps = read_fixture_timestamps(
        "vc08_offsets.csv"
    )

    assert len(timestamps) == 2

    normalized = [
        normalize_iso8601(value)
        for value in timestamps
    ]

    expected = datetime.fromisoformat(
        "2026-10-01T08:00:00Z"
    )

    assert normalized[0] == expected
    assert normalized[1] == expected
    assert normalized[0] == normalized[1]
