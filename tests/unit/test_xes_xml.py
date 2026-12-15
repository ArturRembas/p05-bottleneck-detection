"""Tests for controlled XML parsing of XES sources."""

from pathlib import Path

import pytest

from core.ingestion.xes_xml import (
    XesXmlError,
    parse_xes_xml,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples" / "event_logs"

XES_NS = "{http://www.xes-standard.org/}"


def assert_error(source, code, **limits):

    with pytest.raises(XesXmlError) as exc:

        parse_xes_xml(
            source,
            **limits,
        )

    assert exc.value.code == code


# ---------------------------------------------------------------------
# Valid XML and lexical preservation
# ---------------------------------------------------------------------


def test_original_xes_fixture():

    source = (
        EXAMPLES / "minimal_log.xes"
    ).read_bytes()

    log = parse_xes_xml(source)

    assert log.tag == XES_NS + "log"

    traces = log.findall(XES_NS + "trace")

    assert len(traces) == 1

    events = traces[0].findall(
        XES_NS + "event"
    )

    assert len(events) == 2

    first_date = events[0].find(
        XES_NS + "date"
    )

    assert first_date.attrib == {
        "key": "time:timestamp",
        "value": "2026-10-01T10:00:00+02:00",
    }


def test_xml_without_namespace():

    root = parse_xes_xml(
        b"<log><trace><event/></trace></log>"
    )

    assert root.tag == "log"

    assert root.find("trace/event") is not None


def test_prefixed_namespace():

    source = (
        b'<xes:log xmlns:xes="http://www.xes-standard.org/">'
        b'<xes:trace><xes:event/></xes:trace>'
        b'</xes:log>'
    )

    root = parse_xes_xml(source)

    assert root.tag == XES_NS + "log"

    assert root.find(
        XES_NS + "trace"
    ) is not None


def test_namespaced_attribute_is_preserved():

    source = (
        b'<log xmlns:test="urn:test" test:version="1"/>'
    )

    root = parse_xes_xml(source)

    assert root.attrib == {
        "{urn:test}version": "1",
    }


def test_attribute_values_are_not_coerced():

    source = (
        b'<log>'
        b'<string key="ID" value="0007"/>'
        b'<string key="Null" value="NULL"/>'
        b'<string key="Empty" value=""/>'
        b'<string key="Space" value=" A01 "/>'
        b'</log>'
    )

    root = parse_xes_xml(source)

    assert [
        child.attrib["value"]
        for child in root
    ] == [
        "0007",
        "NULL",
        "",
        " A01 ",
    ]


def test_predefined_xml_entities():

    source = (
        b'<string key="Activity" '
        b'value="Cutting &amp; Welding"/>'
    )

    root = parse_xes_xml(source)

    assert root.attrib["value"] == (
        "Cutting & Welding"
    )


def test_numeric_character_reference():

    root = parse_xes_xml(
        b'<string value="A&#x20;B"/>'
    )

    assert root.attrib["value"] == "A B"


def test_whitespace_and_comments():

    source = (
        b"<log>\n"
        b"  <!-- synthetic comment -->\n"
        b"  <trace/>\n"
        b"</log>"
    )

    root = parse_xes_xml(source)

    assert len(root) == 1
    assert root[0].tag == "trace"


@pytest.mark.parametrize(
    "encoding",
    ["utf-8", "utf-8-sig", "utf-16"],
)
def test_supported_xml_encodings(encoding):

    declaration = (
        "UTF-16"
        if encoding == "utf-16"
        else "UTF-8"
    )

    source = (
        f'<?xml version="1.0" encoding="{declaration}"?>'
        '<string key="Operation" value="Ébauche"/>'
    ).encode(encoding)

    root = parse_xes_xml(source)

    assert root.attrib["value"] == "Ébauche"


# ---------------------------------------------------------------------
# Invalid or unsupported input
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [None, "text", bytearray(b"<log/>")],
)
def test_invalid_source_type(source):

    assert_error(
        source,
        "INVALID_SOURCE_BYTES",
    )


def test_empty_source():

    assert_error(
        b"",
        "EMPTY_SOURCE_BYTES",
    )


@pytest.mark.parametrize(
    "source",
    [
        b"<log>",
        b"<log><trace></log>",
        b"<log/><log/>",
        b"not xml",
        b'{"events": []}',
        b'<log a="1" a="2"/>',
        b"<log>\x00</log>",
        b"<log>&undefined;</log>",
    ],
)
def test_malformed_xml(source):

    assert_error(
        source,
        "XML_PARSE_ERROR",
    )


def test_unknown_xml_encoding():

    source = (
        b'<?xml version="1.0" encoding="unknown-encoding"?>'
        b'<log/>'
    )

    assert_error(
        source,
        "XML_ENCODING_UNSUPPORTED",
    )


@pytest.mark.parametrize(
    "source",
    [
        b"<log>unexpected text</log>",
        b"<log><![CDATA[unexpected text]]></log>",
    ],
)
def test_non_whitespace_text_is_rejected(source):

    assert_error(
        source,
        "XML_TEXT_CONTENT_UNSUPPORTED",
    )


# ---------------------------------------------------------------------
# Security-oriented parsing restrictions
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        b"<!DOCTYPE log><log/>",

        (
            b'<!DOCTYPE log SYSTEM "file:///nonexistent.dtd">'
            b'<log/>'
        ),

        (
            b'<!DOCTYPE log [<!ENTITY example "synthetic">]>'
            b'<log>&example;</log>'
        ),

        (
            b'<!DOCTYPE log ['
            b'<!ENTITY example SYSTEM "file:///nonexistent.txt">'
            b']><log>&example;</log>'
        ),
    ],
)
def test_dtd_is_rejected(source):

    assert_error(
        source,
        "XML_DTD_FORBIDDEN",
    )


def test_utf16_dtd_is_also_rejected():

    source = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE log><log/>'
    ).encode("utf-16")

    assert_error(
        source,
        "XML_DTD_FORBIDDEN",
    )


def test_processing_instruction_is_rejected():

    source = (
        b'<?xml-stylesheet type="text/xsl" href="example.xsl"?>'
        b'<log/>'
    )

    assert_error(
        source,
        "XML_PROCESSING_INSTRUCTION_FORBIDDEN",
    )


# ---------------------------------------------------------------------
# Configurable parsing limits
# ---------------------------------------------------------------------


def test_source_size_limit():

    assert_error(
        b"<log/>",
        "SOURCE_SIZE_LIMIT_EXCEEDED",
        max_source_bytes=5,
    )


def test_xml_depth_limit():

    assert_error(
        b"<log><trace><event/></trace></log>",
        "XML_DEPTH_LIMIT_EXCEEDED",
        max_depth=2,
    )


def test_xml_element_limit():

    assert_error(
        b"<log><trace/><trace/></log>",
        "XML_ELEMENT_LIMIT_EXCEEDED",
        max_elements=2,
    )


def test_xml_attribute_limit():

    assert_error(
        b'<string key="ID" value="0007"/>',
        "XML_ATTRIBUTE_LIMIT_EXCEEDED",
        max_attributes=1,
    )


def test_exact_limits_are_accepted():

    source = b'<log><trace key="ID"/></log>'

    root = parse_xes_xml(
        source,
        max_source_bytes=len(source),
        max_depth=2,
        max_elements=2,
        max_attributes=1,
    )

    assert len(root) == 1


@pytest.mark.parametrize(
    "limits",
    [
        {"max_source_bytes": 0},
        {"max_depth": -1},
        {"max_elements": True},
        {"max_attributes": 1.5},
    ],
)
def test_invalid_limit_configuration(limits):

    with pytest.raises(ValueError):

        parse_xes_xml(
            b"<log/>",
            **limits,
        )
