"""Tests for the deterministic source-reader interface."""

import hashlib

import pytest

from core.ingestion.source_reader import (
    SourceReaderRegistry,
    source_read_failure,
)
from core.models.common import SourceFormat
from core.models.ingestion import (
    RawEventLog,
    SourceReadResult,
)
from core.models.mapping import CsvParsingSettings
from core.models.validation import ValidationResult


SOURCE_BYTES = b"synthetic source content"


class FakeSourceReader:
    """Controlled reader used only for interface tests."""

    def __init__(
        self,
        source_format,
        *,
        hash_override=None,
    ):
        self.source_format = source_format
        self.hash_override = hash_override
        self.calls = []

    def read(
        self,
        source_bytes,
        *,
        csv_settings=None,
    ):
        self.calls.append(
            (source_bytes, csv_settings)
        )

        digest = self.hash_override or hashlib.sha256(
            source_bytes
        ).hexdigest()

        if self.source_format == SourceFormat.CSV:

            raw_log = RawEventLog(
                input_sha256=digest,
                source_format="csv",
                csv_columns=["ID"],
                records=[],
            )

        else:

            raw_log = RawEventLog(
                input_sha256=digest,
                source_format="xes",
                trace_count=0,
                records=[],
            )

        return SourceReadResult(
            raw_log=raw_log,
            diagnostics=ValidationResult(),
        )


class FailingReader:

    def read(
        self,
        source_bytes,
        *,
        csv_settings=None,
    ):
        return source_read_failure(
            "TEST_PARSE_ERROR",
            "Synthetic parsing failure.",
        )


class InvalidResultReader:

    def read(
        self,
        source_bytes,
        *,
        csv_settings=None,
    ):
        return None


@pytest.fixture
def csv_settings():
    return CsvParsingSettings(
        encoding="utf-8",
        delimiter=",",
        quotechar='"',
        header=True,
    )


@pytest.fixture
def readers():
    return {
        SourceFormat.CSV:
            FakeSourceReader(SourceFormat.CSV),

        SourceFormat.XES:
            FakeSourceReader(SourceFormat.XES),
    }


@pytest.fixture
def registry(readers):
    return SourceReaderRegistry(readers)


def assert_failure(result, expected_code):
    assert not result.is_readable
    assert result.raw_log is None

    assert result.diagnostics.errors[0].code == (
        expected_code
    )


@pytest.mark.parametrize(
    "source_format",
    [SourceFormat.CSV, SourceFormat.XES],
)
def test_dispatch(
    registry,
    readers,
    csv_settings,
    source_format,
):
    settings = (
        csv_settings
        if source_format == SourceFormat.CSV
        else None
    )

    result = registry.read(
        SOURCE_BYTES,
        source_format,
        csv_settings=settings,
    )

    assert result.is_readable

    assert result.raw_log.source_format == source_format

    assert readers[source_format].calls == [
        (SOURCE_BYTES, settings)
    ]

    for other_format, reader in readers.items():
        if other_format != source_format:
            assert reader.calls == []


@pytest.mark.parametrize(
    "source_format",
    ["ocel", "json", None],
)
def test_unsupported_format(registry, source_format):
    result = registry.read(
        SOURCE_BYTES,
        source_format,
    )

    assert_failure(
        result,
        "UNSUPPORTED_SOURCE_FORMAT",
    )


def test_reader_unavailable(csv_settings):
    registry = SourceReaderRegistry({})

    result = registry.read(
        SOURCE_BYTES,
        "csv",
        csv_settings=csv_settings,
    )

    assert_failure(
        result,
        "SOURCE_READER_UNAVAILABLE",
    )


@pytest.mark.parametrize(
    "source",
    [None, "text", bytearray(b"data")],
)
def test_invalid_source_bytes(
    registry,
    source,
    csv_settings,
):
    result = registry.read(
        source,
        "csv",
        csv_settings=csv_settings,
    )

    assert_failure(
        result,
        "INVALID_SOURCE_BYTES",
    )


def test_empty_source(registry, csv_settings):
    result = registry.read(
        b"",
        "csv",
        csv_settings=csv_settings,
    )

    assert_failure(
        result,
        "EMPTY_SOURCE_BYTES",
    )


def test_oversized_source_is_not_dispatched(
    readers,
    csv_settings,
):
    registry = SourceReaderRegistry(
        readers,
        max_source_bytes=4,
    )

    result = registry.read(
        b"12345",
        "csv",
        csv_settings=csv_settings,
    )

    assert_failure(
        result,
        "SOURCE_SIZE_LIMIT_EXCEEDED",
    )

    assert readers[SourceFormat.CSV].calls == []


def test_source_at_exact_size_limit(
    readers,
    csv_settings,
):
    registry = SourceReaderRegistry(
        readers,
        max_source_bytes=4,
    )

    result = registry.read(
        b"1234",
        "csv",
        csv_settings=csv_settings,
    )

    assert result.is_readable


def test_csv_requires_settings(registry):
    result = registry.read(
        SOURCE_BYTES,
        "csv",
    )

    assert_failure(
        result,
        "CSV_SETTINGS_REQUIRED",
    )


def test_xes_rejects_csv_settings(
    registry,
    csv_settings,
):
    result = registry.read(
        SOURCE_BYTES,
        "xes",
        csv_settings=csv_settings,
    )

    assert_failure(
        result,
        "UNEXPECTED_CSV_SETTINGS",
    )


def test_invalid_csv_settings_type(registry):
    result = registry.read(
        SOURCE_BYTES,
        "csv",
        csv_settings={"encoding": "utf-8"},
    )

    assert_failure(
        result,
        "INVALID_CSV_SETTINGS",
    )


def test_invalid_csv_settings_are_revalidated(
    registry,
    csv_settings,
):
    malformed = csv_settings.model_copy(
        update={"delimiter": ";;"}
    )

    result = registry.read(
        SOURCE_BYTES,
        "csv",
        csv_settings=malformed,
    )

    assert_failure(
        result,
        "INVALID_CSV_SETTINGS",
    )


@pytest.mark.parametrize(
    "limit",
    [0, -1, True],
)
def test_invalid_source_size_limit(readers, limit):
    with pytest.raises(ValueError):
        SourceReaderRegistry(
            readers,
            max_source_bytes=limit,
        )


def test_reader_diagnostics_are_preserved(csv_settings):
    registry = SourceReaderRegistry({
        SourceFormat.CSV: FailingReader(),
    })

    result = registry.read(
        SOURCE_BYTES,
        "csv",
        csv_settings=csv_settings,
    )

    assert_failure(
        result,
        "TEST_PARSE_ERROR",
    )


def test_reader_format_mismatch(csv_settings):
    registry = SourceReaderRegistry({
        SourceFormat.CSV:
            FakeSourceReader(SourceFormat.XES),
    })

    result = registry.read(
        SOURCE_BYTES,
        "csv",
        csv_settings=csv_settings,
    )

    assert_failure(
        result,
        "READER_FORMAT_MISMATCH",
    )


def test_reader_source_hash_mismatch(csv_settings):
    registry = SourceReaderRegistry({
        SourceFormat.CSV: FakeSourceReader(
            SourceFormat.CSV,
            hash_override="0" * 64,
        ),
    })

    result = registry.read(
        SOURCE_BYTES,
        "csv",
        csv_settings=csv_settings,
    )

    assert_failure(
        result,
        "READER_SOURCE_HASH_MISMATCH",
    )


def test_invalid_reader_result(csv_settings):
    registry = SourceReaderRegistry({
        SourceFormat.CSV: InvalidResultReader(),
    })

    result = registry.read(
        SOURCE_BYTES,
        "csv",
        csv_settings=csv_settings,
    )

    assert_failure(
        result,
        "INVALID_SOURCE_READER_RESULT",
    )
