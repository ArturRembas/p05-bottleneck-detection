"""Unit tests for deterministic CSV source reading."""

import hashlib
from pathlib import Path

import pytest

from core.ingestion.csv_reader import CsvReader
from core.ingestion.source_reader import SourceReaderRegistry
from core.models.common import SourceFormat
from core.models.mapping import (
    CsvParsingSettings,
    FieldSelector,
)


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "event_logs"

CSV_FIXTURES = sorted(EXAMPLES.rglob("*.csv"))


def settings(**overrides):
    data = {
        "encoding": "utf-8",
        "delimiter": ",",
        "quotechar": '"',
        "header": True,
    }

    data.update(overrides)

    return CsvParsingSettings.model_validate(data)


def assert_failure(result, expected_code):
    assert not result.is_readable
    assert result.raw_log is None
    assert result.diagnostics.errors[0].code == expected_code


def values(record):
    return {
        attribute.name: attribute.value
        for attribute in record.csv_attributes
    }


def test_fixture_inventory():
    assert len(CSV_FIXTURES) == 23


@pytest.mark.parametrize(
    "path",
    CSV_FIXTURES,
    ids=[
        str(path.relative_to(EXAMPLES))
        for path in CSV_FIXTURES
    ],
)
def test_original_csv_fixtures_are_readable(path):

    source = path.read_bytes()

    result = CsvReader().read(
        source,
        csv_settings=settings(),
    )

    # Semantic invalidity does not imply unreadable CSV.
    assert result.is_readable

    log = result.raw_log

    assert log.source_format == SourceFormat.CSV

    assert log.input_sha256 == hashlib.sha256(
        source
    ).hexdigest()

    assert [
        record.source_event_index
        for record in log.records
    ] == list(range(log.event_count))

    assert not result.diagnostics.errors


def test_mapping_source_exact_values():

    source = (
        EXAMPLES / "mapping_source.csv"
    ).read_bytes()

    result = CsvReader().read(
        source,
        csv_settings=settings(),
    )

    log = result.raw_log

    assert log.event_count == 1

    assert log.csv_columns == (
        "Order_ID",
        "Operation",
        "Recorded_At",
    )

    assert values(log.records[0]) == {
        "Order_ID": "0007",
        "Operation": "Cutting",
        "Recorded_At": "2026-10-01T10:00:00+02:00",
    }


def test_completion_only_record_count():

    source = (
        EXAMPLES / "completion_only.csv"
    ).read_bytes()

    result = CsvReader().read(
        source,
        csv_settings=settings(),
    )

    assert result.raw_log.event_count == 4


def test_lifecycle_observations_are_not_collapsed():

    source = (
        EXAMPLES / "paired_lifecycle.csv"
    ).read_bytes()

    result = CsvReader().read(
        source,
        csv_settings=settings(),
    )

    assert result.raw_log.event_count == 3


@pytest.mark.parametrize(
    "identifier",
    ["0007", "NA", "NULL", "nan", "", "   ", " A01 "],
)
def test_lexical_values_are_preserved(identifier):

    source = (
        f"ID,Operation\n{identifier},Cutting\n"
    ).encode("utf-8")

    result = CsvReader().read(
        source,
        csv_settings=settings(),
    )

    assert result.is_readable

    assert values(
        result.raw_log.records[0]
    )["ID"] == identifier


def test_csv_selector():

    result = CsvReader().read(
        b"ID,Operation\n0007,Cutting\n",
        csv_settings=settings(),
    )

    attribute = result.raw_log.records[0].select(
        FieldSelector(
            scope="csv_column",
            name="ID",
        )
    )

    assert attribute.value == "0007"
    assert attribute.xes_type is None


def test_custom_delimiter():

    result = CsvReader().read(
        b"ID;Operation\n0007;Cutting\n",
        csv_settings=settings(delimiter=";"),
    )

    assert values(result.raw_log.records[0]) == {
        "ID": "0007",
        "Operation": "Cutting",
    }


def test_custom_quote_character():

    result = CsvReader().read(
        b"ID;Operation\n0007;'Cutting;CNC'\n",
        csv_settings=settings(
            delimiter=";",
            quotechar="'",
        ),
    )

    assert values(
        result.raw_log.records[0]
    )["Operation"] == "Cutting;CNC"


def test_quoted_delimiter():

    result = CsvReader().read(
        b'ID,Operation\n0007,"Cutting,CNC"\n',
        csv_settings=settings(),
    )

    assert values(
        result.raw_log.records[0]
    )["Operation"] == "Cutting,CNC"


def test_escaped_quote():

    result = CsvReader().read(
        b'ID,Operation\n0007,"Cutting ""A"""\n',
        csv_settings=settings(),
    )

    assert values(
        result.raw_log.records[0]
    )["Operation"] == 'Cutting "A"'


def test_multiline_field_preserves_record_index():

    result = CsvReader().read(
        b'ID,Notes\n001,"first\nsecond"\n002,normal\n',
        csv_settings=settings(),
    )

    log = result.raw_log

    assert log.event_count == 2

    assert values(log.records[0])["Notes"] == (
        "first\nsecond"
    )

    assert log.records[1].source_event_index == 1


@pytest.mark.parametrize(
    "newline",
    ["\n", "\r\n", "\r"],
)
def test_line_endings(newline):

    source = newline.join([
        "ID,Operation",
        "0007,Cutting",
        "",
    ]).encode("utf-8")

    result = CsvReader().read(
        source,
        csv_settings=settings(),
    )

    assert result.raw_log.event_count == 1


def test_source_order_is_not_changed():

    source = (
        b"ID,Timestamp\n"
        b"001,2026-10-01T10:00:00Z\n"
        b"001,2026-10-01T08:00:00Z\n"
    )

    result = CsvReader().read(
        source,
        csv_settings=settings(),
    )

    records = result.raw_log.records

    assert values(records[0])["Timestamp"] == (
        "2026-10-01T10:00:00Z"
    )

    assert values(records[1])["Timestamp"] == (
        "2026-10-01T08:00:00Z"
    )


def test_duplicate_records_are_preserved():

    result = CsvReader().read(
        b"ID,Operation\n001,Cutting\n001,Cutting\n",
        csv_settings=settings(),
    )

    assert result.raw_log.event_count == 2


def test_header_only_source():

    result = CsvReader().read(
        b"ID,Operation\n",
        csv_settings=settings(),
    )

    assert result.is_readable
    assert result.raw_log.event_count == 0

    assert result.diagnostics.warnings[0].code == (
        "EMPTY_SOURCE"
    )


@pytest.mark.parametrize(
    ("source", "expected_code"),
    [
        (b"", "EMPTY_SOURCE_BYTES"),
        (b"\n", "CSV_HEADER_MISSING"),
        (b"ID,ID\n1,2\n", "CSV_DUPLICATE_HEADER"),
        (b"ID, \n1,2\n", "CSV_BLANK_HEADER"),
        (b"ID,\n1,2\n", "CSV_BLANK_HEADER"),
        (b"ID,Name\n1\n", "CSV_RECORD_WIDTH_MISMATCH"),
        (b"ID,Name\n1,A,B\n", "CSV_RECORD_WIDTH_MISMATCH"),
        (b"ID,Name\n\n", "CSV_RECORD_WIDTH_MISMATCH"),
        (b'ID,Name\n1,"unfinished', "CSV_PARSE_ERROR"),
        (b"ID,Name\n1,A\x00B\n", "CSV_INVALID_NULL_CHARACTER"),
    ],
)
def test_invalid_csv_structure(source, expected_code):

    result = CsvReader().read(
        source,
        csv_settings=settings(),
    )

    assert_failure(result, expected_code)


@pytest.mark.parametrize(
    "source",
    [None, "text", bytearray(b"ID\n001\n")],
)
def test_invalid_source_type(source):

    result = CsvReader().read(
        source,
        csv_settings=settings(),
    )

    assert_failure(result, "INVALID_SOURCE_BYTES")


@pytest.mark.parametrize(
    "encoding",
    [
        "utf-8",
        "utf-8-sig",
        "latin-1",
        "cp1252",
        "utf-16",
        "utf-16-le",
        "utf-16-be",
    ],
)
def test_supported_encodings(encoding):

    source = (
        "ID,Operation\n0007,Ébauche\n"
    ).encode(encoding)

    result = CsvReader().read(
        source,
        csv_settings=settings(encoding=encoding),
    )

    assert result.is_readable

    assert values(
        result.raw_log.records[0]
    )["Operation"] == "Ébauche"

    assert result.raw_log.input_sha256 == (
        hashlib.sha256(source).hexdigest()
    )


def test_ascii_encoding():

    result = CsvReader().read(
        b"ID,Operation\n0007,Cutting\n",
        csv_settings=settings(encoding="ascii"),
    )

    assert result.is_readable


@pytest.mark.parametrize(
    "encoding",
    ["unknown-encoding", "utf-32"],
)
def test_unsupported_encoding(encoding):

    result = CsvReader().read(
        b"ID\n001\n",
        csv_settings=settings(encoding=encoding),
    )

    assert_failure(
        result,
        "UNSUPPORTED_CSV_ENCODING",
    )


def test_invalid_utf8():

    result = CsvReader().read(
        b"ID,Operation\n001,\xff\n",
        csv_settings=settings(),
    )

    assert_failure(
        result,
        "CSV_DECODING_ERROR",
    )


def test_bom_requires_matching_encoding():

    source = "ID\n0007\n".encode("utf-8-sig")

    result = CsvReader().read(
        source,
        csv_settings=settings(encoding="utf-8"),
    )

    assert_failure(
        result,
        "CSV_UNEXPECTED_BOM",
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"delimiter": '"'},
        {"delimiter": "\n"},
        {"delimiter": "\x00"},
        {"quotechar": "\r"},
    ],
)
def test_invalid_csv_dialect(overrides):

    result = CsvReader().read(
        b"ID\n001\n",
        csv_settings=settings(**overrides),
    )

    assert_failure(
        result,
        "UNSUPPORTED_CSV_DIALECT",
    )


def test_missing_settings():

    result = CsvReader().read(
        b"ID\n001\n"
    )

    assert_failure(
        result,
        "CSV_SETTINGS_REQUIRED",
    )


def test_invalid_settings_type():

    result = CsvReader().read(
        b"ID\n001\n",
        csv_settings={"encoding": "utf-8"},
    )

    assert_failure(
        result,
        "INVALID_CSV_SETTINGS",
    )


def test_invalid_settings_snapshot():

    malformed = settings().model_copy(
        update={"delimiter": ";;"}
    )

    result = CsvReader().read(
        b"ID\n001\n",
        csv_settings=malformed,
    )

    assert_failure(
        result,
        "INVALID_CSV_SETTINGS",
    )


def test_record_limit():

    reader = CsvReader(max_records=1)

    result = reader.read(
        b"ID\n001\n002\n",
        csv_settings=settings(),
    )

    assert_failure(
        result,
        "CSV_RECORD_LIMIT_EXCEEDED",
    )


def test_column_limit():

    reader = CsvReader(max_columns=1)

    result = reader.read(
        b"ID,Name\n001,A\n",
        csv_settings=settings(),
    )

    assert_failure(
        result,
        "CSV_COLUMN_LIMIT_EXCEEDED",
    )


def test_cell_limit():

    reader = CsvReader(max_cells=3)

    result = reader.read(
        b"ID,Name\n001,A\n002,B\n",
        csv_settings=settings(),
    )

    assert_failure(
        result,
        "CSV_CELL_LIMIT_EXCEEDED",
    )


def test_exact_limits_are_accepted():

    reader = CsvReader(
        max_records=2,
        max_columns=2,
        max_cells=4,
    )

    result = reader.read(
        b"ID,Name\n001,A\n002,B\n",
        csv_settings=settings(),
    )

    assert result.is_readable
    assert result.raw_log.event_count == 2


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_records": 0},
        {"max_columns": -1},
        {"max_cells": True},
    ],
)
def test_invalid_reader_limits(kwargs):

    with pytest.raises(ValueError):
        CsvReader(**kwargs)


def test_registry_integration():

    registry = SourceReaderRegistry({
        SourceFormat.CSV: CsvReader(),
    })

    source = (
        EXAMPLES / "mapping_source.csv"
    ).read_bytes()

    result = registry.read(
        source,
        "csv",
        csv_settings=settings(),
    )

    assert result.is_readable
    assert result.raw_log.event_count == 1

    assert values(
        result.raw_log.records[0]
    )["Order_ID"] == "0007"


def test_registry_preserves_parser_failure():

    registry = SourceReaderRegistry({
        SourceFormat.CSV: CsvReader(),
    })

    result = registry.read(
        b"ID,ID\n001,002\n",
        "csv",
        csv_settings=settings(),
    )

    assert_failure(
        result,
        "CSV_DUPLICATE_HEADER",
    )
