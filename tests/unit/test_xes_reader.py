"""Tests for deterministic XES source extraction."""

import hashlib
from pathlib import Path

import pytest

from core.ingestion.csv_reader import CsvReader
from core.ingestion.event_normalizer import normalize_event
from core.ingestion.source_reader import SourceReaderRegistry
from core.ingestion.xes_reader import XesReader
from core.models.common import Lifecycle, SourceFormat
from core.models.mapping import (
    CsvParsingSettings,
    EventLogMapping,
    FieldSelector,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples" / "event_logs"


def xes_source(content):

    return (
        '<log xmlns="http://www.xes-standard.org/">'
        + content
        + "</log>"
    ).encode("utf-8")


def assert_failure(result, expected_code):

    assert not result.is_readable

    assert result.raw_log is None

    assert result.diagnostics.errors[0].code == (
        expected_code
    )


def attributes(items):

    return {
        attribute.name: attribute.value
        for attribute in items
    }


def warning_codes(result):

    return {
        issue.code
        for issue in result.diagnostics.warnings
    }


# ---------------------------------------------------------------------
# Original XES fixture
# ---------------------------------------------------------------------


def test_original_xes_fixture():

    source = (
        EXAMPLES / "minimal_log.xes"
    ).read_bytes()

    result = XesReader().read(source)

    assert result.is_readable

    log = result.raw_log

    assert log.source_format == SourceFormat.XES

    assert log.trace_count == 1

    assert log.event_count == 2

    assert log.input_sha256 == hashlib.sha256(
        source
    ).hexdigest()

    assert result.diagnostics.issues == ()

    first, second = log.records

    assert first.source_event_index == 0
    assert second.source_event_index == 1

    assert first.source_trace_index == 0
    assert second.source_trace_index == 0

    assert attributes(first.xes_trace_attributes) == {
        "concept:name": "P001",
    }

    assert attributes(first.xes_event_attributes) == {
        "concept:name": "Cutting",
        "time:timestamp": "2026-10-01T10:00:00+02:00",
        "lifecycle:transition": "complete",
    }

    assert attributes(second.xes_event_attributes) == {
        "concept:name": "Welding",
        "time:timestamp": "2026-10-01T11:15:00+02:00",
        "lifecycle:transition": "complete",
    }


def test_trace_and_event_selectors_are_distinct():

    source = (
        EXAMPLES / "minimal_log.xes"
    ).read_bytes()

    result = XesReader().read(source)

    record = result.raw_log.records[0]

    case_selector = FieldSelector(
        scope="xes_trace_attribute",
        name="concept:name",
    )

    activity_selector = FieldSelector(
        scope="xes_event_attribute",
        name="concept:name",
    )

    assert record.select(case_selector).value == "P001"

    assert record.select(activity_selector).value == "Cutting"


def test_original_xes_mapping_checksum():

    source = (
        EXAMPLES / "minimal_log.xes"
    ).read_bytes()

    mapping = EventLogMapping.model_validate_json(
        (
            EXAMPLES / "xes_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    result = XesReader().read(source)

    assert result.raw_log.input_sha256 == (
        mapping.input_sha256
    )

    assert mapping.approval.status == "proposed"


# ---------------------------------------------------------------------
# Namespaces, attributes and source traversal
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        b"<log><trace><event/></trace></log>",

        (
            b'<x:log xmlns:x="http://www.xes-standard.org/">'
            b'<x:trace><x:event/></x:trace>'
            b'</x:log>'
        ),

        xes_source("<trace><event/></trace>"),
    ],
)
def test_supported_namespace_representations(source):

    result = XesReader().read(source)

    assert result.is_readable

    assert result.raw_log.trace_count == 1

    assert result.raw_log.event_count == 1


@pytest.mark.parametrize(
    ("attribute_type", "value"),
    [
        ("string", "0007"),
        ("string", ""),
        ("string", " A01 "),
        ("date", "2026-10-01T10:00:00+02:00"),
        ("int", "0007"),
        ("float", "1.2300"),
        ("boolean", "true"),
        (
            "id",
            "00000000-0000-0000-0000-000000000001",
        ),
    ],
)
def test_primitive_attributes_are_preserved(
    attribute_type,
    value,
):

    source = xes_source(
        "<trace><event>"
        f'<{attribute_type} key="example" value="{value}"/>'
        "</event></trace>"
    )

    result = XesReader().read(source)

    assert result.is_readable

    attribute = (
        result.raw_log.records[0]
        .xes_event_attributes[0]
    )

    assert attribute.name == "example"

    assert attribute.value == value

    assert attribute.xes_type == attribute_type


def test_primitive_values_are_not_semantically_validated():

    source = xes_source(
        "<trace><event>"
        '<date key="time:timestamp" value="invalid"/>'
        "</event></trace>"
    )

    result = XesReader().read(source)

    assert result.is_readable

    assert (
        result.raw_log.records[0]
        .xes_event_attributes[0].value
        == "invalid"
    )


def test_source_trace_and_event_order():

    source = xes_source(
        "<trace>"
        '<string key="concept:name" value="P002"/>'
        "<event>"
        '<string key="concept:name" value="Welding"/>'
        "</event>"
        "<event>"
        '<string key="concept:name" value="Cutting"/>'
        "</event>"
        "</trace>"
        "<trace>"
        '<string key="concept:name" value="P001"/>'
        "<event>"
        '<string key="concept:name" value="Inspection"/>'
        "</event>"
        "</trace>"
    )

    result = XesReader().read(source)

    assert result.is_readable

    log = result.raw_log

    assert log.event_count == 3

    assert log.trace_count == 2

    assert [
        record.source_event_index
        for record in log.records
    ] == [0, 1, 2]

    assert [
        record.source_trace_index
        for record in log.records
    ] == [0, 0, 1]

    assert [
        attributes(
            record.xes_event_attributes
        )["concept:name"]
        for record in log.records
    ] == [
        "Welding",
        "Cutting",
        "Inspection",
    ]


def test_trace_attributes_after_event_are_available():

    source = xes_source(
        "<trace>"
        "<event/>"
        '<string key="concept:name" value="P001"/>'
        "</trace>"
    )

    result = XesReader().read(source)

    assert result.is_readable

    assert attributes(
        result.raw_log.records[0]
        .xes_trace_attributes
    ) == {
        "concept:name": "P001"
    }


def test_duplicate_looking_events_are_preserved():

    source = xes_source(
        "<trace>"
        '<event><string key="a" value="A"/></event>'
        '<event><string key="a" value="A"/></event>'
        "</trace>"
    )

    result = XesReader().read(source)

    assert result.raw_log.event_count == 2


def test_empty_event_is_preserved_for_profiling():

    result = XesReader().read(
        xes_source("<trace><event/></trace>")
    )

    assert result.is_readable

    record = result.raw_log.records[0]

    assert record.xes_event_attributes == ()


# ---------------------------------------------------------------------
# Readable logs with limitations
# ---------------------------------------------------------------------


def test_empty_trace_indices_are_preserved():

    source = xes_source(
        "<trace><event/><event/></trace>"
        "<trace/>"
        "<trace><event/></trace>"
    )

    result = XesReader().read(source)

    assert result.is_readable

    assert result.raw_log.trace_count == 3

    assert [
        record.source_trace_index
        for record in result.raw_log.records
    ] == [0, 0, 2]

    assert warning_codes(result) == {
        "XES_EMPTY_TRACES"
    }


@pytest.mark.parametrize(
    ("content", "expected_trace_count", "codes"),
    [
        (
            "",
            0,
            {"EMPTY_SOURCE"},
        ),
        (
            "<trace/>",
            1,
            {"EMPTY_SOURCE", "XES_EMPTY_TRACES"},
        ),
    ],
)
def test_xes_without_events(
    content,
    expected_trace_count,
    codes,
):

    result = XesReader().read(
        xes_source(content)
    )

    assert result.is_readable

    assert result.raw_log.event_count == 0

    assert result.raw_log.trace_count == (
        expected_trace_count
    )

    assert warning_codes(result) == codes


def test_log_metadata_is_not_applied_implicitly():

    source = xes_source(
        '<extension name="Concept" prefix="concept" '
        'uri="http://www.xes-standard.org/concept.xesext"/>'
        '<classifier name="Activity" keys="concept:name"/>'
        '<string key="log_name" value="Synthetic log"/>'
        "<trace><event/></trace>"
    )

    result = XesReader().read(source)

    assert result.is_readable

    assert warning_codes(result) == {
        "XES_LOG_ATTRIBUTES_IGNORED",
        "XES_EXTENSIONS_NOT_APPLIED",
        "XES_CLASSIFIERS_NOT_APPLIED",
    }

    record = result.raw_log.records[0]

    assert record.xes_trace_attributes == ()

    assert record.xes_event_attributes == ()


# ---------------------------------------------------------------------
# Invalid or unsupported XES structures
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "expected_code"),
    [
        (
            b"<process/>",
            "XES_INVALID_ROOT",
        ),
        (
            b'<log xmlns="urn:unsupported"/>',
            "XES_INVALID_ROOT",
        ),
        (
            b'<log xmlns:x="urn:other"><x:trace/></log>',
            "XES_NAMESPACE_MISMATCH",
        ),
        (
            xes_source('<trace xmlns=""/>'),
            "XES_NAMESPACE_MISMATCH",
        ),
        (
            xes_source("<event/>"),
            "XES_UNSUPPORTED_LOG_ELEMENT",
        ),
        (
            xes_source("<global scope='event'/>"),
            "XES_GLOBAL_ATTRIBUTES_UNSUPPORTED",
        ),
        (
            xes_source("<extension><trace/></extension>"),
            "XES_INVALID_DECLARATION",
        ),
        (
            xes_source("<list key='example'/>"),
            "XES_UNSUPPORTED_LOG_ELEMENT",
        ),
        (
            xes_source("<trace><list key='example'/></trace>"),
            "XES_ATTRIBUTE_TYPE_UNSUPPORTED",
        ),
        (
            xes_source(
                "<trace><event>"
                '<container key="example"/>'
                "</event></trace>"
            ),
            "XES_ATTRIBUTE_TYPE_UNSUPPORTED",
        ),
        (
            xes_source(
                "<trace><event>"
                '<string key="a" value="A">'
                '<string key="b" value="B"/>'
                "</string>"
                "</event></trace>"
            ),
            "XES_NESTED_ATTRIBUTE_UNSUPPORTED",
        ),
        (
            xes_source(
                "<trace><event>"
                '<string key="a"/>'
                "</event></trace>"
            ),
            "XES_INVALID_ATTRIBUTE",
        ),
        (
            xes_source(
                "<trace><event>"
                '<string value="A"/>'
                "</event></trace>"
            ),
            "XES_INVALID_ATTRIBUTE",
        ),
        (
            xes_source(
                "<trace><event>"
                '<string key="a" value="A" other="B"/>'
                "</event></trace>"
            ),
            "XES_INVALID_ATTRIBUTE",
        ),
        (
            xes_source(
                "<trace><event>"
                '<string key=" " value="A"/>'
                "</event></trace>"
            ),
            "XES_BLANK_ATTRIBUTE_KEY",
        ),
        (
            xes_source(
                '<trace identifier="P001"><event/></trace>'
            ),
            "XES_TRACE_XML_ATTRIBUTES_UNSUPPORTED",
        ),
        (
            xes_source(
                '<trace><event identifier="E001"/></trace>'
            ),
            "XES_EVENT_XML_ATTRIBUTES_UNSUPPORTED",
        ),
    ],
)
def test_unsupported_xes_structures(
    source,
    expected_code,
):

    result = XesReader().read(source)

    assert_failure(
        result,
        expected_code,
    )


@pytest.mark.parametrize(
    "content",
    [
        (
            '<string key="a" value="A"/>'
            '<string key="a" value="B"/>'
        ),
        (
            "<trace>"
            '<string key="a" value="A"/>'
            '<string key="a" value="B"/>'
            "</trace>"
        ),
        (
            "<trace><event>"
            '<string key="a" value="A"/>'
            '<int key="a" value="1"/>'
            "</event></trace>"
        ),
    ],
)
def test_duplicate_attributes_are_rejected(content):

    result = XesReader().read(
        xes_source(content)
    )

    assert_failure(
        result,
        "XES_DUPLICATE_ATTRIBUTE",
    )


def test_structure_error_location():

    source = xes_source(
        "<trace>"
        "<event/>"
        "<event>"
        '<string key="example"/>'
        "</event>"
        "</trace>"
    )

    result = XesReader().read(source)

    assert_failure(
        result,
        "XES_INVALID_ATTRIBUTE",
    )

    assert result.diagnostics.errors[0].location == (
        "traces",
        0,
        "events",
        1,
        "attributes",
        0,
    )


@pytest.mark.parametrize(
    ("source", "expected_code"),
    [
        (b"", "EMPTY_SOURCE_BYTES"),
        (b"<log>", "XML_PARSE_ERROR"),
        (
            b"<!DOCTYPE log><log/>",
            "XML_DTD_FORBIDDEN",
        ),
        (
            b"<?test example?><log/>",
            "XML_PROCESSING_INSTRUCTION_FORBIDDEN",
        ),
        (
            b'{"events": []}',
            "XML_PARSE_ERROR",
        ),
    ],
)
def test_xml_diagnostics_are_preserved(
    source,
    expected_code,
):

    result = XesReader().read(source)

    assert_failure(
        result,
        expected_code,
    )


def test_csv_settings_are_not_accepted():

    result = XesReader().read(
        b"<log/>",
        csv_settings=CsvParsingSettings(
            encoding="utf-8",
            delimiter=",",
            quotechar='"',
            header=True,
        ),
    )

    assert_failure(
        result,
        "UNEXPECTED_CSV_SETTINGS",
    )


# ---------------------------------------------------------------------
# Resource limits
# ---------------------------------------------------------------------


def test_event_limit():

    reader = XesReader(max_events=1)

    result = reader.read(
        xes_source(
            "<trace><event/><event/></trace>"
        )
    )

    assert_failure(
        result,
        "XES_EVENT_LIMIT_EXCEEDED",
    )


def test_scope_attribute_limit():

    reader = XesReader(
        max_scope_attributes=1
    )

    result = reader.read(
        xes_source(
            "<trace><event>"
            '<string key="a" value="A"/>'
            '<string key="b" value="B"/>'
            "</event></trace>"
        )
    )

    assert_failure(
        result,
        "XES_SCOPE_ATTRIBUTE_LIMIT_EXCEEDED",
    )


def test_trace_attributes_count_towards_association_limit():

    reader = XesReader(
        max_attribute_associations=1
    )

    result = reader.read(
        xes_source(
            "<trace>"
            '<string key="case" value="P001"/>'
            "<event/>"
            "<event/>"
            "</trace>"
        )
    )

    assert_failure(
        result,
        "XES_ATTRIBUTE_ASSOCIATION_LIMIT_EXCEEDED",
    )


def test_exact_limits_are_accepted():

    reader = XesReader(
        max_events=2,
        max_scope_attributes=1,
        max_attribute_associations=4,
    )

    result = reader.read(
        xes_source(
            "<trace>"
            '<string key="case" value="P001"/>'
            '<event><string key="a" value="A"/></event>'
            '<event><string key="a" value="B"/></event>'
            "</trace>"
        )
    )

    assert result.is_readable

    assert result.raw_log.event_count == 2


def test_source_byte_limit():

    result = XesReader(
        max_source_bytes=5
    ).read(b"<log/>")

    assert_failure(
        result,
        "SOURCE_SIZE_LIMIT_EXCEEDED",
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_source_bytes": 0},
        {"max_events": -1},
        {"max_scope_attributes": True},
        {"max_attribute_associations": 1.5},
    ],
)
def test_invalid_limit_configuration(kwargs):

    with pytest.raises(ValueError):

        XesReader(**kwargs)


# ---------------------------------------------------------------------
# Reader registry and canonical event integration
# ---------------------------------------------------------------------


def test_registry_supports_csv_and_xes():

    registry = SourceReaderRegistry({
        SourceFormat.CSV: CsvReader(),
        SourceFormat.XES: XesReader(),
    })

    xes_result = registry.read(
        (EXAMPLES / "minimal_log.xes").read_bytes(),
        "xes",
    )

    csv_result = registry.read(
        (EXAMPLES / "mapping_source.csv").read_bytes(),
        "csv",
        csv_settings=CsvParsingSettings(
            encoding="utf-8",
            delimiter=",",
            quotechar='"',
            header=True,
        ),
    )

    assert xes_result.is_readable

    assert csv_result.is_readable

    assert xes_result.raw_log.source_format == "xes"

    assert csv_result.raw_log.source_format == "csv"


def test_registry_preserves_xes_failure():

    registry = SourceReaderRegistry({
        SourceFormat.XES: XesReader(),
    })

    result = registry.read(
        b"<process/>",
        "xes",
    )

    assert_failure(
        result,
        "XES_INVALID_ROOT",
    )


def test_original_vc04_xes_to_canonical_events():

    source = (
        EXAMPLES / "minimal_log.xes"
    ).read_bytes()

    mapping = EventLogMapping.model_validate_json(
        (
            EXAMPLES / "xes_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    result = XesReader().read(source)

    assert result.is_readable

    assert mapping.approval.status == "proposed"

    normalized = [
        normalize_event(record, mapping)
        for record in result.raw_log.records
    ]

    assert all(
        item.is_valid
        for item in normalized
    )

    assert all(
        not item.diagnostics.issues
        for item in normalized
    )

    first, second = [
        item.event
        for item in normalized
    ]

    assert first.case_id == second.case_id == "P001"

    assert first.activity == "Cutting"

    assert second.activity == "Welding"

    assert first.lifecycle == Lifecycle.COMPLETE

    assert second.lifecycle == Lifecycle.COMPLETE

    assert first.timestamp.isoformat() == (
        "2026-10-01T08:00:00+00:00"
    )

    assert second.timestamp.isoformat() == (
        "2026-10-01T09:15:00+00:00"
    )

    assert (
        second.timestamp - first.timestamp
    ).total_seconds() == 4500
