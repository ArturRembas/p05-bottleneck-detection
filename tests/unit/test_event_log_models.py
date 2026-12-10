"""Tests for canonical event-log models and invariants."""

from copy import deepcopy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from core.models.event_log import (
    CanonicalEvent,
    CanonicalEventLog,
    EventLogMetadata,
)


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "event_logs"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def payload():
    return load_json(EXAMPLES / "canonical_log.json")


@pytest.fixture
def schema_validator():
    schema = load_json(
        ROOT / "schemas" / "canonical_event_log.schema.json"
    )

    return Draft202012Validator(
        schema,
        format_checker=FormatChecker(),
    )


def test_valid_canonical_fixture(payload):
    log = CanonicalEventLog.model_validate(payload)

    assert len(log.events) == 1
    assert log.events[0].case_id == "0007"
    assert log.metadata.schema_version == "0.1.0"


def test_json_serialization_matches_schema(
    payload,
    schema_validator,
):
    log = CanonicalEventLog.model_validate(payload)

    serialized = log.model_dump(mode="json")

    schema_validator.validate(serialized)


def test_json_round_trip(payload):
    original = CanonicalEventLog.model_validate(payload)

    restored = CanonicalEventLog.model_validate_json(
        original.model_dump_json()
    )

    assert restored == original


@pytest.mark.parametrize(
    "filename",
    [
        "vc05_missing_activity.json",
        "vc05_empty_events.json",
        "vc06_case_id.json",
        "vc06_activity.json",
        "vc06_timestamp.json",
        "vc08_noncanonical_offset.json",
        "vc17_missing_generated_index.json",
    ],
)
def test_invalid_structural_fixtures(filename):
    data = load_json(EXAMPLES / "validation" / filename)

    with pytest.raises(ValidationError):
        CanonicalEventLog.model_validate(data)


def test_optional_null_fixture():
    data = load_json(
        EXAMPLES / "validation" / "vc17_optional_nulls.json"
    )

    log = CanonicalEventLog.model_validate(data)

    assert len(log.events) == len(data["events"])


def test_duplicate_explicit_event_ids():
    data = load_json(
        EXAMPLES
        / "validation"
        / "vc12_cross_record_duplicate_id.json"
    )

    with pytest.raises(
        ValidationError,
        match="Duplicate event_id",
    ):
        CanonicalEventLog.model_validate(data)


def test_duplicate_source_indices(payload):
    first = payload["events"][0]
    second = deepcopy(first)

    first["event_id"] = "E001"
    second["event_id"] = "E002"

    payload["events"].append(second)

    with pytest.raises(
        ValidationError,
        match="Duplicate source_event_index",
    ):
        CanonicalEventLog.model_validate(payload)


def test_similar_observations_are_preserved(payload):
    first = payload["events"][0]
    first["event_id"] = None

    second = deepcopy(first)
    second["source_event_index"] = (
        first["source_event_index"] + 1
    )

    payload["events"].append(second)

    log = CanonicalEventLog.model_validate(payload)

    assert len(log.events) == 2


def test_event_identity_is_dataset_wide(payload):
    first = payload["events"][0]
    first["event_id"] = "E001"

    second = deepcopy(first)
    second["case_id"] = "another-case"
    second["source_event_index"] = (
        first["source_event_index"] + 1
    )

    payload["events"].append(second)

    with pytest.raises(
        ValidationError,
        match="Duplicate event_id",
    ):
        CanonicalEventLog.model_validate(payload)


def test_non_consecutive_indices_are_allowed(payload):
    first = payload["events"][0]
    first["event_id"] = None

    second = deepcopy(first)
    second["source_event_index"] = (
        first["source_event_index"] + 10
    )

    payload["events"].append(second)

    log = CanonicalEventLog.model_validate(payload)

    assert len(log.events) == 2


def test_input_order_is_preserved(payload):
    first = payload["events"][0]
    first["event_id"] = None
    first["source_event_index"] = 2

    second = deepcopy(first)
    second["source_event_index"] = 1

    payload["events"].append(second)

    log = CanonicalEventLog.model_validate(payload)

    assert [
        event.source_event_index for event in log.events
    ] == [2, 1]


def test_temporal_inconsistency_preserves_observation():
    event = CanonicalEvent(
        case_id="0007",
        activity="Welding",
        timestamp="2026-10-01T10:00:00Z",
        start_timestamp="2026-10-01T09:00:00Z",
        queue_entry="2026-10-01T09:15:00Z",
        source_event_index=0,
    )

    assert event.queue_entry > event.start_timestamp


@pytest.mark.parametrize(
    "identifier",
    ["0007", "NA", "NULL", "nan", " A01 "],
)
def test_identifiers_are_preserved(identifier):
    event = CanonicalEvent(
        case_id=identifier,
        activity="Cutting",
        timestamp="2026-10-01T08:00:00Z",
        source_event_index=0,
    )

    assert event.case_id == identifier


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", "9.0.0"),
        ("source_format", "ocel"),
        ("mapping_version", 0),
        ("mapping_version", True),
        ("normalized_timezone", "Europe/Rome"),
        ("input_sha256", "invalid"),
        ("case_notion", ""),
        ("mapping_id", ""),
        ("quality_report_ref", ""),
        ("timestamp_semantics", "assumed"),
    ],
)
def test_invalid_metadata(payload, field, value):
    data = deepcopy(payload["metadata"])
    data[field] = value

    with pytest.raises(ValidationError):
        EventLogMetadata.model_validate(data)


@pytest.mark.parametrize(
    "field",
    [
        "schema_version",
        "input_sha256",
        "source_format",
        "case_notion",
        "mapping_id",
        "mapping_version",
        "timestamp_semantics",
        "normalized_timezone",
        "quality_report_ref",
    ],
)
def test_missing_required_metadata(payload, field):
    data = deepcopy(payload["metadata"])
    data.pop(field)

    with pytest.raises(ValidationError):
        EventLogMetadata.model_validate(data)


@pytest.mark.parametrize(
    "field",
    [
        "case_id",
        "activity",
        "timestamp",
        "source_event_index",
    ],
)
def test_missing_required_event_field(payload, field):
    data = deepcopy(payload["events"][0])
    data.pop(field)

    with pytest.raises(ValidationError):
        CanonicalEvent.model_validate(data)


def test_unknown_event_field_is_rejected(payload):
    data = deepcopy(payload["events"][0])
    data["unexpected"] = "value"

    with pytest.raises(ValidationError):
        CanonicalEvent.model_validate(data)


def test_unknown_metadata_field_is_rejected(payload):
    data = deepcopy(payload["metadata"])
    data["unexpected"] = "value"

    with pytest.raises(ValidationError):
        EventLogMetadata.model_validate(data)


def test_unknown_log_field_is_rejected(payload):
    payload["unexpected"] = "value"

    with pytest.raises(ValidationError):
        CanonicalEventLog.model_validate(payload)


def test_event_is_frozen(payload):
    log = CanonicalEventLog.model_validate(payload)

    with pytest.raises(ValidationError):
        log.events[0].case_id = "modified"


def test_metadata_is_frozen(payload):
    log = CanonicalEventLog.model_validate(payload)

    with pytest.raises(ValidationError):
        log.metadata.mapping_version = 2


def test_event_collection_is_immutable(payload):
    log = CanonicalEventLog.model_validate(payload)

    assert isinstance(log.events, tuple)

    with pytest.raises(ValidationError):
        log.events = ()
