"""Tests for complete deterministic canonical log normalization."""

from datetime import datetime
import hashlib
import json
from pathlib import Path

import pytest

from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from core.ingestion.csv_reader import CsvReader
from core.ingestion.normalizer import (
    LogNormalizationResult,
    normalize_log,
)
from core.ingestion.xes_reader import XesReader
from core.models.mapping import EventLogMapping
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples" / "event_logs"

QUALITY_REF = "synthetic-quality-001"


def payload(filename):

    return json.loads(
        (EXAMPLES / filename).read_text(
            encoding="utf-8"
        )
    )


def csv_mapping(source, **optional_fields):

    data = payload(
        "confirmed_mapping.example.json"
    )

    data["input_sha256"] = hashlib.sha256(
        source
    ).hexdigest()

    data["approval"] = {"status": "proposed"}

    data["field_mapping"] = {
        field: {
            "scope": "csv_column",
            "name": column,
        }
        for field, column in {
            "case_id": "case_id",
            "activity": "activity",
            "timestamp": "timestamp",
            **optional_fields,
        }.items()
    }

    return EventLogMapping.model_validate(data)


def csv_read(source, mapping):

    result = CsvReader().read(
        source,
        csv_settings=mapping.transformations.csv,
    )

    assert result.is_readable

    return result.raw_log


def normalize_csv(source, **optional_fields):

    mapping = csv_mapping(
        source,
        **optional_fields,
    )

    return normalize_log(
        csv_read(source, mapping),
        mapping,
        quality_report_ref=QUALITY_REF,
    )


def fixture_bytes(filename):

    return (EXAMPLES / filename).read_bytes()


def error_codes(result):

    return {
        issue.code
        for issue in result.diagnostics.errors
    }


def warning_codes(result):

    return {
        issue.code
        for issue in result.diagnostics.warnings
    }


def assert_schema_valid(log):

    schema = json.loads(
        (
            ROOT
            / "schemas"
            / "canonical_event_log.schema.json"
        ).read_text(encoding="utf-8")
    )

    validator = Draft202012Validator(
        schema,
        format_checker=FormatChecker(),
    )

    validator.validate(
        log.model_dump(
            mode="json",
            exclude_unset=True,
        )
    )


# ---------------------------------------------------------
# Original canonical example and provenance
# ---------------------------------------------------------


def test_original_vc17_canonical_log():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = EventLogMapping.model_validate(
        payload("confirmed_mapping.example.json")
    )

    result = normalize_log(
        csv_read(source, mapping),
        mapping,
        quality_report_ref=QUALITY_REF,
    )

    assert result.is_valid

    assert result.source_event_count == 1
    assert result.normalized_event_count == 1

    assert result.diagnostics.issues == ()

    log = result.canonical_log

    expected = log.__class__.model_validate(
        payload("canonical_log.json")
    )

    assert log == expected

    assert log.events[0].case_id == "0007"

    assert_schema_valid(log)


def test_completion_only_log():

    result = normalize_csv(
        fixture_bytes("completion_only.csv")
    )

    assert result.is_valid

    assert result.source_event_count == 4
    assert result.normalized_event_count == 4

    events = result.canonical_log.events

    assert [event.activity for event in events] == [
        "Cutting",
        "CNC Milling",
        "Welding",
        "Quality Control",
    ]

    assert all(
        event.lifecycle is None
        for event in events
    )

    assert all(
        event.start_timestamp is None
        for event in events
    )

    assert all(
        event.queue_entry is None
        for event in events
    )

    assert_schema_valid(result.canonical_log)


def test_metadata_provenance():

    source = fixture_bytes(
        "completion_only.csv"
    )

    mapping = csv_mapping(source)

    result = normalize_log(
        csv_read(source, mapping),
        mapping,
        quality_report_ref="test-quality-reference",
    )

    metadata = result.canonical_log.metadata

    assert metadata.input_sha256 == (
        hashlib.sha256(source).hexdigest()
    )

    assert metadata.mapping_id == mapping.mapping_id

    assert metadata.mapping_version == (
        mapping.mapping_version
    )

    assert metadata.case_notion == mapping.case_notion

    assert metadata.schema_version == "0.1.0"

    assert metadata.normalized_timezone == "UTC"

    assert metadata.timestamp_semantics == (
        mapping.timestamp_semantics
    )

    assert metadata.quality_report_ref == (
        "test-quality-reference"
    )


@pytest.mark.parametrize(
    "reference",
    [None, "", "   ", 7],
)
def test_invalid_quality_report_reference(reference):

    source = fixture_bytes(
        "completion_only.csv"
    )

    mapping = csv_mapping(source)

    result = normalize_log(
        csv_read(source, mapping),
        mapping,
        quality_report_ref=reference,
    )

    assert not result.is_valid

    assert result.canonical_log is None

    assert error_codes(result) == {
        "QUALITY_REPORT_REFERENCE_REQUIRED"
    }


# ---------------------------------------------------------
# Atomic failure
# ---------------------------------------------------------


def test_invalid_record_blocks_complete_log():

    source = (
        b"case_id,activity,timestamp\n"
        b"P001,A,2026-10-01T08:00:00Z\n"
        b",B,2026-10-01T09:00:00Z\n"
        b"P001,C,2026-10-01T10:00:00Z\n"
    )

    result = normalize_csv(source)

    assert not result.is_valid

    assert result.source_event_count == 3

    assert result.normalized_event_count == 0

    assert result.canonical_log is None

    assert error_codes(result) == {
        "SOURCE_VALUE_MISSING"
    }

    assert result.diagnostics.errors[0].location == (
        "records", 1, "case_id"
    )


def test_multiple_invalid_records_are_reported():

    source = (
        b"case_id,activity,timestamp\n"
        b",A,2026-10-01T08:00:00Z\n"
        b"P001,,2026-10-01T09:00:00Z\n"
        b"P001,C,invalid\n"
    )

    result = normalize_csv(source)

    assert not result.is_valid

    assert result.canonical_log is None

    assert len(result.diagnostics.errors) == 3

    assert [
        issue.location[1]
        for issue in result.diagnostics.errors
    ] == [0, 1, 2]


@pytest.mark.parametrize(
    ("filename", "expected_code"),
    [
        (
            "validation/vc05_empty.csv",
            "SOURCE_HAS_NO_EVENTS",
        ),
        (
            "validation/vc05_missing_column.csv",
            "SOURCE_SELECTOR_UNAVAILABLE",
        ),
        (
            "validation/vc06_null_case.csv",
            "SOURCE_VALUE_MISSING",
        ),
        (
            "validation/vc06_blank_activity.csv",
            "SOURCE_VALUE_MISSING",
        ),
        (
            "validation/vc06_invalid_timestamp.csv",
            "TIMESTAMP_INVALID_FORMAT",
        ),
    ],
)
def test_original_blocking_fixtures(
    filename,
    expected_code,
):

    result = normalize_csv(
        fixture_bytes(filename)
    )

    assert not result.is_valid

    assert result.canonical_log is None

    assert expected_code in error_codes(result)


def test_source_mapping_hash_mismatch():

    source = fixture_bytes(
        "completion_only.csv"
    )

    actual_mapping = csv_mapping(source)

    other_mapping = csv_mapping(
        b"different source"
    )

    result = normalize_log(
        csv_read(source, actual_mapping),
        other_mapping,
        quality_report_ref=QUALITY_REF,
    )

    assert not result.is_valid

    assert error_codes(result) == {
        "SOURCE_MAPPING_HASH_MISMATCH"
    }


# ---------------------------------------------------------
# Ordering and ambiguity
# ---------------------------------------------------------


def test_deterministic_ordering():

    source = (
        b"case_id,activity,timestamp\n"
        b"P002,D,2026-10-01T10:00:00Z\n"
        b"P001,B,2026-10-01T09:00:00Z\n"
        b"P001,A,2026-10-01T08:00:00Z\n"
        b"P002,C,2026-10-01T08:00:00Z\n"
    )

    result = normalize_csv(source)

    assert result.is_valid

    events = result.canonical_log.events

    assert [
        event.source_event_index
        for event in events
    ] == [2, 1, 3, 0]

    assert [
        event.activity
        for event in events
    ] == ["A", "B", "C", "D"]

    assert warning_codes(result) == {
        "SOURCE_EVENTS_OUT_OF_ORDER"
    }

    assert normalize_csv(source) == result


def test_original_vc11_ties():

    result = normalize_csv(
        fixture_bytes(
            "validation/vc11_ties.csv"
        )
    )

    assert result.is_valid

    assert [
        event.source_event_index
        for event in result.canonical_log.events
    ] == [0, 1]

    assert "TIMESTAMP_ORDER_AMBIGUITY" in (
        warning_codes(result)
    )


def test_original_vc08_equal_utc_instants():

    result = normalize_csv(
        fixture_bytes(
            "validation/vc08_offsets.csv"
        )
    )

    assert result.is_valid

    first, second = result.canonical_log.events

    assert first.timestamp == second.timestamp

    assert first.source_event_index == 0
    assert second.source_event_index == 1

    assert "TIMESTAMP_ORDER_AMBIGUITY" in (
        warning_codes(result)
    )


def test_equal_timestamps_in_distinct_cases_are_not_ties():

    source = (
        b"case_id,activity,timestamp\n"
        b"P001,A,2026-10-01T08:00:00Z\n"
        b"P002,B,2026-10-01T08:00:00Z\n"
    )

    result = normalize_csv(source)

    assert result.is_valid

    assert "TIMESTAMP_ORDER_AMBIGUITY" not in (
        warning_codes(result)
    )


def test_original_vc20_case_boundaries():

    result = normalize_csv(
        fixture_bytes(
            "validation/vc20_case_boundaries.csv"
        )
    )

    assert result.is_valid

    events = result.canonical_log.events

    assert len(events) == 4

    assert len({
        event.case_id
        for event in events
    }) == 2

    assert events[0].case_id == events[1].case_id

    assert events[2].case_id == events[3].case_id

    assert events[1].case_id != events[2].case_id


# ---------------------------------------------------------
# Duplicate observations and event identity
# ---------------------------------------------------------


def test_original_vc12_potential_duplicates():

    result = normalize_csv(
        fixture_bytes(
            "validation/vc12_potential_duplicates.csv"
        )
    )

    assert result.is_valid

    assert result.normalized_event_count == 2

    assert "POTENTIAL_DUPLICATE_OBSERVATION" in (
        warning_codes(result)
    )


def test_original_vc12_duplicate_event_id():

    result = normalize_csv(
        fixture_bytes(
            "validation/vc12_duplicate_event_id.csv"
        ),
        event_id="event_id",
    )

    assert not result.is_valid

    assert result.canonical_log is None

    assert error_codes(result) == {
        "DUPLICATE_EVENT_ID"
    }


def test_distinct_event_ids_preserve_distinct_observations():

    source = (
        b"event_id,case_id,activity,timestamp\n"
        b"E001,P001,A,2026-10-01T08:00:00Z\n"
        b"E002,P001,A,2026-10-01T08:00:00Z\n"
    )

    result = normalize_csv(
        source,
        event_id="event_id",
    )

    assert result.is_valid

    assert result.normalized_event_count == 2

    assert "POTENTIAL_DUPLICATE_OBSERVATION" not in (
        warning_codes(result)
    )


def test_duplicate_event_id_across_cases_is_rejected():

    source = (
        b"event_id,case_id,activity,timestamp\n"
        b"E001,P001,A,2026-10-01T08:00:00Z\n"
        b"E001,P002,B,2026-10-01T09:00:00Z\n"
    )

    result = normalize_csv(
        source,
        event_id="event_id",
    )

    assert not result.is_valid

    assert error_codes(result) == {
        "DUPLICATE_EVENT_ID"
    }


# ---------------------------------------------------------
# Optional data and temporal evidence
# ---------------------------------------------------------


def test_invalid_optional_value_preserves_log():

    source = (
        b"case_id,activity,timestamp,start\n"
        b"P001,A,2026-10-01T08:00:00Z,invalid\n"
    )

    result = normalize_csv(
        source,
        start_timestamp="start",
    )

    assert result.is_valid

    assert result.normalized_event_count == 1

    event = result.canonical_log.events[0]

    assert event.start_timestamp is None

    assert warning_codes(result) == {
        "TIMESTAMP_INVALID_FORMAT"
    }

    assert_schema_valid(result.canonical_log)


def test_unavailable_optional_selector_preserves_log():

    source = fixture_bytes(
        "completion_only.csv"
    )

    result = normalize_csv(
        source,
        resource_id="UnknownColumn",
    )

    assert result.is_valid

    assert result.normalized_event_count == 4

    assert {
        "SOURCE_SELECTOR_UNAVAILABLE",
        "SOURCE_ATTRIBUTE_MISSING",
    }.issubset(warning_codes(result))


@pytest.mark.parametrize(
    "filename",
    [
        "complete_temporal_log.csv",
        "validation/vc09_queue_after_start.csv",
        "validation/vc10_completion_before_start.csv",
        "validation/vc19_zero_wait.csv",
    ],
)
def test_observed_temporal_endpoints_are_preserved(filename):

    result = normalize_csv(
        fixture_bytes(filename),
        activity_instance_id="activity_instance_id",
        resource_id="resource_id",
        start_timestamp="start_timestamp",
        queue_entry="queue_entry",
    )

    assert result.is_valid

    event = result.canonical_log.events[0]

    assert event.start_timestamp is not None
    assert event.queue_entry is not None

    assert_schema_valid(result.canonical_log)


# ---------------------------------------------------------
# XES normalization and trace identity
# ---------------------------------------------------------


def test_original_vc04_complete_candidate_log():

    source = fixture_bytes(
        "minimal_log.xes"
    )

    mapping = EventLogMapping.model_validate(
        payload("xes_mapping.example.json")
    )

    result = normalize_log(
        XesReader().read(source).raw_log,
        mapping,
        quality_report_ref=QUALITY_REF,
    )

    assert result.is_valid

    assert mapping.approval.status == "proposed"

    assert result.normalized_event_count == 2

    log = result.canonical_log

    first, second = log.events

    assert first.case_id == second.case_id == "P001"

    assert first.activity == "Cutting"
    assert second.activity == "Welding"

    assert first.timestamp == datetime.fromisoformat(
        "2026-10-01T08:00:00Z"
    )

    assert second.timestamp == datetime.fromisoformat(
        "2026-10-01T09:15:00Z"
    )

    assert (
        second.timestamp - first.timestamp
    ).total_seconds() == 4500

    assert_schema_valid(log)


@pytest.mark.parametrize(
    ("second_case", "expected_valid"),
    [
        ("P001", False),
        ("P002", True),
    ],
)
def test_xes_trace_case_identity(
    second_case,
    expected_valid,
):

    source = (
        "<log>"
        '<trace><string key="concept:name" value="P001"/>'
        '<event><string key="concept:name" value="A"/>'
        '<date key="time:timestamp" '
        'value="2026-10-01T08:00:00Z"/></event></trace>'
        f'<trace><string key="concept:name" value="{second_case}"/>'
        '<event><string key="concept:name" value="B"/>'
        '<date key="time:timestamp" '
        'value="2026-10-01T09:00:00Z"/></event></trace>'
        "</log>"
    ).encode("utf-8")

    data = payload("xes_mapping.example.json")

    data["input_sha256"] = hashlib.sha256(
        source
    ).hexdigest()

    del data["field_mapping"]["lifecycle"]

    mapping = EventLogMapping.model_validate(data)

    result = normalize_log(
        XesReader().read(source).raw_log,
        mapping,
        quality_report_ref=QUALITY_REF,
    )

    assert result.is_valid == expected_valid

    if expected_valid:

        assert result.normalized_event_count == 2

    else:

        assert result.canonical_log is None

        assert error_codes(result) == {
            "XES_CASE_ID_COLLISION"
        }


# ---------------------------------------------------------
# Result invariants
# ---------------------------------------------------------


def test_result_requires_log_or_error():

    with pytest.raises(ValidationError):

        LogNormalizationResult(
            source_event_count=1,
            diagnostics=ValidationResult(),
        )


def test_result_rejects_log_with_blocking_error():

    valid = normalize_csv(
        fixture_bytes("completion_only.csv")
    )

    with pytest.raises(ValidationError):

        LogNormalizationResult(
            source_event_count=4,
            canonical_log=valid.canonical_log,
            diagnostics=ValidationResult(
                issues=[
                    ValidationIssue(
                        code="TEST_ERROR",
                        message="Synthetic blocking error.",
                    )
                ]
            ),
        )


def test_result_rejects_inconsistent_counts():

    valid = normalize_csv(
        fixture_bytes("completion_only.csv")
    )

    with pytest.raises(ValidationError):

        LogNormalizationResult(
            source_event_count=5,
            canonical_log=valid.canonical_log,
            diagnostics=ValidationResult(),
        )
