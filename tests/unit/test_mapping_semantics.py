"""Tests for source-bound semantic mapping validation."""

import hashlib
import json
from pathlib import Path

import pytest

from core.ingestion.csv_reader import CsvReader
from core.ingestion.event_normalizer import normalize_event
from core.ingestion.mapping_semantics import (
    validate_mapping_semantics,
)
from core.ingestion.timestamp_normalizer import (
    validate_declared_timezone,
)
from core.ingestion.timestamp_rules import (
    validate_timestamp_format,
)
from core.ingestion.xes_reader import XesReader
from core.models.mapping import EventLogMapping


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "event_logs"


def load_payload(filename):

    return json.loads(
        (EXAMPLES / filename).read_text(
            encoding="utf-8"
        )
    )


def csv_mapping(source, **field_overrides):

    payload = load_payload(
        "confirmed_mapping.example.json"
    )

    payload["input_sha256"] = hashlib.sha256(
        source
    ).hexdigest()

    payload["approval"] = {"status": "proposed"}

    for field, column in field_overrides.items():

        payload["field_mapping"][field] = {
            "scope": "csv_column",
            "name": column,
        }

    return EventLogMapping.model_validate(payload)


def csv_read(source, mapping):

    result = CsvReader().read(
        source,
        csv_settings=mapping.transformations.csv,
    )

    assert result.is_readable

    return result.raw_log


def error_codes(result):

    return {
        issue.code
        for issue in result.errors
    }


def warning_codes(result):

    return {
        issue.code
        for issue in result.warnings
    }


@pytest.fixture
def csv_source():

    return (
        EXAMPLES / "mapping_source.csv"
    ).read_bytes()


# ---------------------------------------------------------
# Original mapping/source compatibility
# ---------------------------------------------------------


def test_original_csv_mapping():

    source = (
        EXAMPLES / "mapping_source.csv"
    ).read_bytes()

    mapping = EventLogMapping.model_validate(
        load_payload(
            "confirmed_mapping.example.json"
        )
    )

    raw_log = csv_read(
        source,
        mapping,
    )

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert result.is_valid

    assert result.issues == ()


def test_original_proposed_xes_mapping():

    source = (
        EXAMPLES / "minimal_log.xes"
    ).read_bytes()

    mapping = EventLogMapping.model_validate(
        load_payload(
            "xes_mapping.example.json"
        )
    )

    raw_log = XesReader().read(source).raw_log

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert mapping.approval.status == "proposed"

    assert result.is_valid

    assert result.issues == ()


@pytest.mark.parametrize(
    "status",
    ["proposed", "rejected"],
)
def test_v2_does_not_establish_confirmation(
    csv_source,
    status,
):

    payload = csv_mapping(
        csv_source
    ).to_contract_dict()

    payload["approval"] = {
        "status": status
    }

    mapping = EventLogMapping.model_validate(
        payload
    )

    raw_log = csv_read(
        csv_source,
        mapping,
    )

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert result.is_valid

    assert mapping.approval.status == status


# ---------------------------------------------------------
# Source identity
# ---------------------------------------------------------


def test_source_format_mismatch(csv_source):

    mapping = EventLogMapping.model_validate(
        load_payload(
            "xes_mapping.example.json"
        )
    )

    raw_log = csv_read(
        csv_source,
        csv_mapping(csv_source),
    )

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert not result.is_valid

    assert "SOURCE_MAPPING_FORMAT_MISMATCH" in (
        error_codes(result)
    )


def test_source_hash_mismatch(csv_source):

    mapping = csv_mapping(
        b"different source bytes"
    )

    raw_log = csv_read(
        csv_source,
        mapping,
    )

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert not result.is_valid

    assert error_codes(result) == {
        "SOURCE_MAPPING_HASH_MISMATCH"
    }


def test_hash_comparison_is_case_insensitive(csv_source):

    payload = csv_mapping(
        csv_source
    ).to_contract_dict()

    payload["input_sha256"] = (
        payload["input_sha256"].upper()
    )

    mapping = EventLogMapping.model_validate(
        payload
    )

    raw_log = csv_read(
        csv_source,
        mapping,
    )

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert result.is_valid


def test_header_only_source_is_not_normalizable():

    source = (
        b"Order_ID,Operation,Recorded_At\n"
    )

    mapping = csv_mapping(source)

    raw_log = csv_read(
        source,
        mapping,
    )

    assert raw_log.event_count == 0

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert not result.is_valid

    assert error_codes(result) == {
        "SOURCE_HAS_NO_EVENTS"
    }


# ---------------------------------------------------------
# Selector availability
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    ["case_id", "activity", "timestamp"],
)
def test_required_selector_unavailable(
    csv_source,
    field,
):

    mapping = csv_mapping(
        csv_source,
        **{field: "UnknownColumn"},
    )

    raw_log = csv_read(
        csv_source,
        mapping,
    )

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert not result.is_valid

    assert result.errors[0].code == (
        "SOURCE_SELECTOR_UNAVAILABLE"
    )

    assert result.errors[0].location == (
        "field_mapping",
        field,
    )


@pytest.mark.parametrize(
    "field",
    [
        "event_id",
        "activity_instance_id",
        "resource_id",
        "lifecycle",
        "start_timestamp",
        "queue_entry",
    ],
)
def test_optional_selector_unavailable(
    csv_source,
    field,
):

    mapping = csv_mapping(
        csv_source,
        **{field: "UnknownColumn"},
    )

    raw_log = csv_read(
        csv_source,
        mapping,
    )

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert result.is_valid

    assert result.warnings[0].code == (
        "SOURCE_SELECTOR_UNAVAILABLE"
    )

    assert result.warnings[0].location == (
        "field_mapping",
        field,
    )


def test_selector_matching_is_exact(csv_source):

    mapping = csv_mapping(
        csv_source,
        case_id="order_id",
    )

    result = validate_mapping_semantics(
        csv_read(csv_source, mapping),
        mapping,
    )

    assert not result.is_valid


def test_original_vc05_missing_column():

    source = (
        EXAMPLES
        / "validation"
        / "vc05_missing_column.csv"
    ).read_bytes()

    mapping = csv_mapping(
        source,
        case_id="case_id",
        activity="activity",
        timestamp="timestamp",
    )

    raw_log = csv_read(
        source,
        mapping,
    )

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert not result.is_valid

    assert error_codes(result) == {
        "SOURCE_SELECTOR_UNAVAILABLE"
    }

    assert result.errors[0].location == (
        "field_mapping",
        "timestamp",
    )


def test_xes_scope_is_not_inferred():

    source = (
        EXAMPLES / "minimal_log.xes"
    ).read_bytes()

    payload = load_payload(
        "xes_mapping.example.json"
    )

    # time:timestamp exists at event level,
    # but not at trace level.
    payload["field_mapping"]["case_id"] = {
        "scope": "xes_trace_attribute",
        "name": "time:timestamp",
    }

    mapping = EventLogMapping.model_validate(
        payload
    )

    raw_log = XesReader().read(source).raw_log

    result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert not result.is_valid

    assert result.errors[0].location == (
        "field_mapping",
        "case_id",
    )


# ---------------------------------------------------------
# Preventive transformation validation
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "fmt",
    [
        "iso8601",
        "ISO8601",
        "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
    ],
)
def test_supported_format_configuration(fmt):

    validate_timestamp_format(fmt)


@pytest.mark.parametrize(
    "zone",
    [None, "UTC", "Europe/Rome"],
)
def test_supported_timezone_configuration(zone):

    validate_declared_timezone(zone)


def test_unsupported_general_format(csv_source):

    payload = csv_mapping(
        csv_source
    ).to_contract_dict()

    payload["transformations"]["timestamp_format"] = (
        "%y-%m-%d"
    )

    mapping = EventLogMapping.model_validate(
        payload
    )

    result = validate_mapping_semantics(
        csv_read(csv_source, mapping),
        mapping,
    )

    assert not result.is_valid

    assert error_codes(result) == {
        "TIMESTAMP_FORMAT_UNSUPPORTED"
    }

    assert result.errors[0].location == (
        "transformations",
        "timestamp_format",
    )


def test_invalid_general_timezone_is_rejected_even_with_offset(
    csv_source,
):

    payload = csv_mapping(
        csv_source
    ).to_contract_dict()

    payload["source_timezone"] = "Invalid/Timezone"

    mapping = EventLogMapping.model_validate(
        payload
    )

    result = validate_mapping_semantics(
        csv_read(csv_source, mapping),
        mapping,
    )

    assert not result.is_valid

    assert error_codes(result) == {
        "SOURCE_TIMEZONE_INVALID"
    }


@pytest.mark.parametrize(
    ("rule", "expected_code", "property_name"),
    [
        (
            {"timestamp_format": "%y-%m-%d"},
            "TIMESTAMP_FORMAT_UNSUPPORTED",
            "timestamp_format",
        ),
        (
            {"source_timezone": "Invalid/Timezone"},
            "SOURCE_TIMEZONE_INVALID",
            "source_timezone",
        ),
    ],
)
def test_invalid_optional_configuration_with_empty_values(
    rule,
    expected_code,
    property_name,
):

    source = (
        b"Order_ID,Operation,Recorded_At,Start\n"
        b"0007,Cutting,2026-10-01T10:00:00+02:00,\n"
    )

    payload = csv_mapping(
        source,
        start_timestamp="Start",
    ).to_contract_dict()

    payload["transformations"]["field_time_rules"] = {
        "start_timestamp": rule,
    }

    mapping = EventLogMapping.model_validate(
        payload
    )

    result = validate_mapping_semantics(
        csv_read(source, mapping),
        mapping,
    )

    assert not result.is_valid

    assert error_codes(result) == {
        expected_code
    }

    assert result.errors[0].location == (
        "transformations",
        "field_time_rules",
        "start_timestamp",
        property_name,
    )


def test_explicit_null_timezone_is_valid_configuration(
    csv_source,
):

    payload = csv_mapping(
        csv_source
    ).to_contract_dict()

    payload["source_timezone"] = "Europe/Rome"

    payload["transformations"]["field_time_rules"] = {
        "timestamp": {
            "source_timezone": None,
        },
    }

    mapping = EventLogMapping.model_validate(
        payload
    )

    result = validate_mapping_semantics(
        csv_read(csv_source, mapping),
        mapping,
    )

    assert result.is_valid

    assert result.issues == ()


def test_unused_timestamp_rule_is_reported(csv_source):

    payload = csv_mapping(
        csv_source
    ).to_contract_dict()

    payload["transformations"]["field_time_rules"] = {
        "start_timestamp": {
            "source_timezone": "UTC",
        },
    }

    mapping = EventLogMapping.model_validate(
        payload
    )

    result = validate_mapping_semantics(
        csv_read(csv_source, mapping),
        mapping,
    )

    assert result.is_valid

    assert warning_codes(result) == {
        "UNUSED_TIMESTAMP_RULE"
    }


def test_unused_invalid_rule_is_still_rejected(csv_source):

    payload = csv_mapping(
        csv_source
    ).to_contract_dict()

    payload["transformations"]["field_time_rules"] = {
        "queue_entry": {
            "timestamp_format": "%y",
        },
    }

    mapping = EventLogMapping.model_validate(
        payload
    )

    result = validate_mapping_semantics(
        csv_read(csv_source, mapping),
        mapping,
    )

    assert not result.is_valid

    assert error_codes(result) == {
        "TIMESTAMP_FORMAT_UNSUPPORTED"
    }

    assert warning_codes(result) == {
        "UNUSED_TIMESTAMP_RULE"
    }


# ---------------------------------------------------------
# V2 does not establish per-record validity
# ---------------------------------------------------------


def test_selector_availability_does_not_validate_values():

    source = (
        b"Order_ID,Operation,Recorded_At\n"
        b"0007,Cutting,invalid\n"
    )

    mapping = csv_mapping(source)

    raw_log = csv_read(
        source,
        mapping,
    )

    semantic_result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert semantic_result.is_valid

    event_result = normalize_event(
        raw_log.records[0],
        mapping,
    )

    assert not event_result.is_valid

    assert error_codes(
        event_result.diagnostics
    ) == {
        "TIMESTAMP_INVALID_FORMAT"
    }


def test_partial_xes_selector_availability():

    source = (
        b"<log><trace>"
        b'<string key="concept:name" value="P001"/>'
        b"<event>"
        b'<string key="concept:name" value="Cutting"/>'
        b'<date key="time:timestamp" '
        b'value="2026-10-01T08:00:00Z"/>'
        b"</event>"
        b"<event>"
        b'<string key="concept:name" value="Welding"/>'
        b"</event>"
        b"</trace></log>"
    )

    payload = load_payload(
        "xes_mapping.example.json"
    )

    payload["input_sha256"] = hashlib.sha256(
        source
    ).hexdigest()

    del payload["field_mapping"]["lifecycle"]

    mapping = EventLogMapping.model_validate(
        payload
    )

    raw_log = XesReader().read(source).raw_log

    semantic_result = validate_mapping_semantics(
        raw_log,
        mapping,
    )

    assert semantic_result.is_valid

    first = normalize_event(
        raw_log.records[0],
        mapping,
    )

    second = normalize_event(
        raw_log.records[1],
        mapping,
    )

    assert first.is_valid

    assert not second.is_valid

    assert error_codes(
        second.diagnostics
    ) == {
        "SOURCE_ATTRIBUTE_MISSING"
    }
