"""Tests for deterministic single-event normalization."""

from datetime import datetime
import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.ingestion.csv_reader import CsvReader
from core.ingestion.event_normalizer import (
    EventNormalizationResult,
    normalize_event,
)
from core.models.common import Lifecycle
from core.models.ingestion import (
    RawAttribute,
    RawEventRecord,
)
from core.models.mapping import EventLogMapping
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "event_logs"


def csv_mapping(source=b"synthetic", **optional_fields):

    payload = json.loads(
        (
            EXAMPLES / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    payload["input_sha256"] = hashlib.sha256(
        source
    ).hexdigest()

    payload["approval"] = {"status": "proposed"}

    payload["field_mapping"] = {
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

    return EventLogMapping.model_validate(payload)


def raw_csv(values=None, *, index=0):

    if values is None:
        values = {
            "case_id": "0007",
            "activity": "Cutting",
            "timestamp": "2026-10-01T10:00:00+02:00",
        }

    return RawEventRecord(
        source_event_index=index,
        csv_attributes=tuple(
            RawAttribute(
                name=name,
                value=value,
            )
            for name, value in values.items()
        ),
    )


def valid_values():
    return {
        "case_id": "0007",
        "activity": "Cutting",
        "timestamp": "2026-10-01T10:00:00+02:00",
    }


def read_fixture(filename, mapping):

    source = (EXAMPLES / filename).read_bytes()

    result = CsvReader().read(
        source,
        csv_settings=mapping.transformations.csv,
    )

    assert result.is_readable

    return result.raw_log.records


def test_minimal_canonical_event():

    result = normalize_event(
        raw_csv(index=7),
        csv_mapping(),
    )

    assert result.is_valid

    event = result.event

    assert event.case_id == "0007"
    assert event.activity == "Cutting"

    assert event.timestamp == datetime.fromisoformat(
        "2026-10-01T08:00:00Z"
    )

    assert event.source_event_index == 7

    assert result.diagnostics.issues == ()


def test_unmapped_optional_fields_are_omitted():

    result = normalize_event(
        raw_csv(),
        csv_mapping(),
    )

    data = result.event.model_dump(
        mode="json",
        exclude_unset=True,
    )

    assert set(data) == {
        "case_id",
        "activity",
        "timestamp",
        "source_event_index",
    }


@pytest.mark.parametrize(
    "field",
    ["case_id", "activity", "timestamp"],
)
def test_missing_required_attribute(field):

    values = valid_values()
    del values[field]

    result = normalize_event(
        raw_csv(values, index=4),
        csv_mapping(),
    )

    assert not result.is_valid
    assert result.event is None

    issue = result.diagnostics.errors[0]

    assert issue.code == "SOURCE_ATTRIBUTE_MISSING"

    assert issue.location == (
        "records", 4, field,
    )


@pytest.mark.parametrize(
    "field",
    ["case_id", "activity", "timestamp"],
)
@pytest.mark.parametrize(
    "value",
    ["", "   "],
)
def test_missing_required_value(field, value):

    values = valid_values()
    values[field] = value

    result = normalize_event(
        raw_csv(values),
        csv_mapping(),
    )

    assert not result.is_valid
    assert result.event is None

    assert result.diagnostics.errors[0].code == (
        "SOURCE_VALUE_MISSING"
    )


def test_invalid_required_timestamp():

    values = valid_values()
    values["timestamp"] = "invalid"

    result = normalize_event(
        raw_csv(values),
        csv_mapping(),
    )

    assert not result.is_valid
    assert result.event is None

    assert result.diagnostics.errors[0].code == (
        "TIMESTAMP_INVALID_FORMAT"
    )


def test_multiple_mandatory_errors_are_reported():

    result = normalize_event(
        raw_csv({
            "case_id": "",
            "activity": " ",
            "timestamp": "invalid",
        }),
        csv_mapping(),
    )

    assert not result.is_valid

    assert len(result.diagnostics.errors) == 3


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
def test_missing_optional_attribute_preserves_event(field):

    result = normalize_event(
        raw_csv(),
        csv_mapping(**{field: field}),
    )

    assert result.is_valid

    assert getattr(result.event, field) is None

    assert result.diagnostics.warnings[0].code == (
        "SOURCE_ATTRIBUTE_MISSING"
    )


def test_blank_optional_value():

    values = valid_values()
    values["resource"] = "   "

    result = normalize_event(
        raw_csv(values),
        csv_mapping(resource_id="resource"),
    )

    assert result.is_valid
    assert result.event.resource_id is None

    assert result.diagnostics.warnings[0].code == (
        "SOURCE_VALUE_MISSING"
    )


@pytest.mark.parametrize(
    "field",
    ["start_timestamp", "queue_entry"],
)
def test_invalid_optional_timestamp_preserves_event(field):

    values = valid_values()
    values[field] = "invalid"

    result = normalize_event(
        raw_csv(values),
        csv_mapping(**{field: field}),
    )

    assert result.is_valid
    assert getattr(result.event, field) is None

    issue = result.diagnostics.warnings[0]

    assert issue.code == "TIMESTAMP_INVALID_FORMAT"

    assert issue.location == (
        "records", 0, field,
    )


def test_optional_configuration_error_is_blocking():

    mapping = csv_mapping(
        start_timestamp="start"
    )

    payload = mapping.to_contract_dict()

    payload["transformations"]["field_time_rules"] = {
        "start_timestamp": {
            "timestamp_format": "%y-%m-%d",
        }
    }

    mapping = EventLogMapping.model_validate(payload)

    values = valid_values()
    values["start"] = "26-10-01"

    result = normalize_event(
        raw_csv(values),
        mapping,
    )

    assert not result.is_valid

    assert result.diagnostics.errors[0].code == (
        "TIMESTAMP_FORMAT_UNSUPPORTED"
    )


def test_optional_identifiers_are_preserved():

    values = valid_values()

    values.update({
        "event": "000001",
        "instance": " A01 ",
        "machine": "NULL",
    })

    result = normalize_event(
        raw_csv(values),
        csv_mapping(
            event_id="event",
            activity_instance_id="instance",
            resource_id="machine",
        ),
    )

    assert result.is_valid
    assert result.event.event_id == "000001"
    assert result.event.activity_instance_id == " A01 "
    assert result.event.resource_id == "NULL"


@pytest.mark.parametrize(
    "field",
    ["case_id", "resource_id"],
)
def test_declared_null_marker(field):

    payload = csv_mapping(
        resource_id="resource_id"
    ).to_contract_dict()

    payload["transformations"]["additional_null_markers"] = [
        "NOT_AVAILABLE"
    ]

    mapping = EventLogMapping.model_validate(payload)

    values = valid_values()
    values[field] = "NOT_AVAILABLE"

    result = normalize_event(
        raw_csv(values),
        mapping,
    )

    if field == "case_id":

        assert not result.is_valid

        assert result.diagnostics.errors[0].code == (
            "SOURCE_VALUE_MISSING"
        )

    else:

        assert result.is_valid
        assert result.event.resource_id is None

        assert result.diagnostics.warnings[0].code == (
            "SOURCE_VALUE_MISSING"
        )


@pytest.mark.parametrize(
    ("source_value", "expected", "has_warning"),
    [
        ("BEGIN", Lifecycle.START, False),
        ("END", Lifecycle.COMPLETE, False),
        ("OTHER_STATE", Lifecycle.UNKNOWN, True),
        ("complete", Lifecycle.UNKNOWN, True),
        ("UNCLASSIFIED", Lifecycle.UNKNOWN, False),
    ],
)
def test_lifecycle_mapping(
    source_value,
    expected,
    has_warning,
):

    payload = csv_mapping(
        lifecycle="state"
    ).to_contract_dict()

    payload["transformations"]["lifecycle_mapping"] = {
        "BEGIN": "start",
        "END": "complete",
        "UNCLASSIFIED": "unknown",
    }

    mapping = EventLogMapping.model_validate(payload)

    values = valid_values()
    values["state"] = source_value

    result = normalize_event(
        raw_csv(values),
        mapping,
    )

    assert result.is_valid
    assert result.event.lifecycle == expected

    assert bool(result.diagnostics.warnings) == has_warning

    if has_warning:

        assert result.diagnostics.warnings[0].code == (
            "LIFECYCLE_UNMAPPED"
        )


def test_field_specific_time_rule():

    payload = csv_mapping(
        start_timestamp="start"
    ).to_contract_dict()

    payload["transformations"]["field_time_rules"] = {
        "start_timestamp": {
            "timestamp_format": "%d/%m/%Y %H:%M:%S",
            "source_timezone": "Europe/Rome",
        }
    }

    mapping = EventLogMapping.model_validate(payload)

    values = valid_values()
    values["start"] = "01/10/2026 09:45:00"

    result = normalize_event(
        raw_csv(values),
        mapping,
    )

    assert result.is_valid

    assert result.event.start_timestamp == (
        datetime.fromisoformat("2026-10-01T07:45:00Z")
    )


def test_unknown_timestamp_semantics_do_not_infer_lifecycle():

    payload = csv_mapping().to_contract_dict()

    payload["timestamp_semantics"] = "unknown"

    mapping = EventLogMapping.model_validate(payload)

    result = normalize_event(
        raw_csv(),
        mapping,
    )

    assert result.is_valid
    assert result.event.lifecycle is None


# ---------------------------------------------------------------------
# XES attribute selection and type restrictions
# ---------------------------------------------------------------------


def xes_mapping():

    return EventLogMapping.model_validate_json(
        (
            EXAMPLES / "xes_mapping.example.json"
        ).read_text(encoding="utf-8")
    )


def raw_xes(
    *,
    case_type="string",
    activity_type="string",
    timestamp_type="date",
    lifecycle_type="string",
):

    return RawEventRecord(
        source_event_index=0,
        source_trace_index=0,

        xes_trace_attributes=(
            RawAttribute(
                name="concept:name",
                value="P001",
                xes_type=case_type,
            ),
        ),

        xes_event_attributes=(
            RawAttribute(
                name="concept:name",
                value="Cutting",
                xes_type=activity_type,
            ),
            RawAttribute(
                name="time:timestamp",
                value="2026-10-01T10:00:00+02:00",
                xes_type=timestamp_type,
            ),
            RawAttribute(
                name="lifecycle:transition",
                value="complete",
                xes_type=lifecycle_type,
            ),
        ),
    )


def test_xes_trace_and_event_selection():

    result = normalize_event(
        raw_xes(),
        xes_mapping(),
    )

    assert result.is_valid
    assert result.event.case_id == "P001"
    assert result.event.activity == "Cutting"
    assert result.event.lifecycle == Lifecycle.COMPLETE

    assert result.event.timestamp == (
        datetime.fromisoformat("2026-10-01T08:00:00Z")
    )


def test_xes_id_type_is_supported():

    result = normalize_event(
        raw_xes(case_type="id"),
        xes_mapping(),
    )

    assert result.is_valid
    assert result.event.case_id == "P001"


def test_xes_string_timestamp_is_supported():

    result = normalize_event(
        raw_xes(timestamp_type="string"),
        xes_mapping(),
    )

    assert result.is_valid


@pytest.mark.parametrize(
    "overrides",
    [
        {"case_type": "int"},
        {"activity_type": "boolean"},
        {"timestamp_type": "float"},
    ],
)
def test_unsupported_required_xes_type(overrides):

    result = normalize_event(
        raw_xes(**overrides),
        xes_mapping(),
    )

    assert not result.is_valid

    assert result.diagnostics.errors[0].code == (
        "XES_ATTRIBUTE_TYPE_UNSUPPORTED"
    )


def test_unsupported_optional_xes_type():

    result = normalize_event(
        raw_xes(lifecycle_type="int"),
        xes_mapping(),
    )

    assert result.is_valid
    assert result.event.lifecycle is None

    assert result.diagnostics.warnings[0].code == (
        "XES_ATTRIBUTE_TYPE_UNSUPPORTED"
    )


def test_source_format_mismatch():

    result = normalize_event(
        raw_csv(),
        xes_mapping(),
    )

    assert not result.is_valid

    assert result.diagnostics.errors[0].code == (
        "SOURCE_MAPPING_FORMAT_MISMATCH"
    )


# ---------------------------------------------------------------------
# Original TASK-03 fixtures
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "expected_code"),
    [
        (
            "validation/vc05_missing_column.csv",
            "SOURCE_ATTRIBUTE_MISSING",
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
def test_original_invalid_mandatory_fixtures(
    filename,
    expected_code,
):

    source = (EXAMPLES / filename).read_bytes()
    mapping = csv_mapping(source)

    records = read_fixture(
        filename,
        mapping,
    )

    assert len(records) == 1

    result = normalize_event(
        records[0],
        mapping,
    )

    assert not result.is_valid

    assert result.diagnostics.errors[0].code == (
        expected_code
    )


def test_original_vc17_canonical_event():

    source = (
        EXAMPLES / "mapping_source.csv"
    ).read_bytes()

    mapping = EventLogMapping.model_validate_json(
        (
            EXAMPLES / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    records = read_fixture(
        "mapping_source.csv",
        mapping,
    )

    result = normalize_event(
        records[0],
        mapping,
    )

    assert result.is_valid
    assert result.event.case_id == "0007"

    expected = json.loads(
        (EXAMPLES / "canonical_log.json").read_text(
            encoding="utf-8"
        )
    )["events"][0]

    from core.models.event_log import CanonicalEvent

    assert result.event == (
        CanonicalEvent.model_validate(expected)
    )


@pytest.mark.parametrize(
    "filename",
    [
        "validation/vc09_queue_after_start.csv",
        "validation/vc10_completion_before_start.csv",
    ],
)
def test_inconsistent_temporal_endpoints_are_preserved(
    filename,
):

    source = (EXAMPLES / filename).read_bytes()

    mapping = csv_mapping(
        source,
        start_timestamp="start_timestamp",
        queue_entry="queue_entry",
    )

    records = read_fixture(
        filename,
        mapping,
    )

    result = normalize_event(
        records[0],
        mapping,
    )

    assert result.is_valid

    assert result.event.start_timestamp is not None
    assert result.event.queue_entry is not None

    if "vc09" in filename:
        assert (
            result.event.queue_entry
            > result.event.start_timestamp
        )

    else:
        assert (
            result.event.timestamp
            < result.event.start_timestamp
        )


def test_duplicate_looking_observations_are_preserved():

    mapping = csv_mapping()

    first = normalize_event(
        raw_csv(index=0),
        mapping,
    )

    second = normalize_event(
        raw_csv(index=1),
        mapping,
    )

    assert first.is_valid
    assert second.is_valid

    assert first.event.source_event_index == 0
    assert second.event.source_event_index == 1


# ---------------------------------------------------------------------
# Result consistency
# ---------------------------------------------------------------------


def test_result_requires_event_or_blocking_diagnostic():

    with pytest.raises(ValidationError):

        EventNormalizationResult(
            diagnostics=ValidationResult(),
        )


def test_result_cannot_contain_event_and_blocking_error():

    valid = normalize_event(
        raw_csv(),
        csv_mapping(),
    )

    with pytest.raises(ValidationError):

        EventNormalizationResult(
            event=valid.event,

            diagnostics=ValidationResult(
                issues=(
                    ValidationIssue(
                        code="TEST_ERROR",
                        message="Synthetic blocking error.",
                    ),
                )
            ),
        )
