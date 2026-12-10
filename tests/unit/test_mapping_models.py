"""Tests for declarative event-log mapping models."""

from copy import deepcopy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from core.models.common import ApprovalStatus
from core.models.mapping import (
    CsvParsingSettings,
    EventLogMapping,
    FieldTimeRule,
    MappingApproval,
)


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "event_logs"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def payload():
    return load_json(EXAMPLES / "confirmed_mapping.example.json")


@pytest.fixture
def schema_validator():
    schema = load_json(
        ROOT / "schemas" / "event_log_mapping.schema.json"
    )

    return Draft202012Validator(
        schema,
        format_checker=FormatChecker(),
    )


VALID_FIXTURES = [
    "confirmed_mapping.example.json",
    "xes_mapping.example.json",
    "validation/vc16_proposed.json",
    "validation/vc16_rejected.json",
    "validation/vc16_stale_revision.json",
    "validation/vc16_wrong_hash.json",
]


INVALID_FIXTURES = [
    "validation/vc04_wrong_trace_scope.json",
    "validation/vc05_missing_mapping.json",
    "validation/vc16_missing_confirmation.json",
    "validation/vc18_unsupported_format.json",
]


@pytest.mark.parametrize("filename", VALID_FIXTURES)
def test_structurally_valid_fixtures(
    filename,
    schema_validator,
):
    data = load_json(EXAMPLES / filename)

    schema_validator.validate(data)

    mapping = EventLogMapping.model_validate(data)

    schema_validator.validate(mapping.to_contract_dict())


@pytest.mark.parametrize("filename", INVALID_FIXTURES)
def test_structurally_invalid_fixtures(
    filename,
    schema_validator,
):
    data = load_json(EXAMPLES / filename)

    assert not schema_validator.is_valid(data)

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(data)


@pytest.mark.parametrize("filename", VALID_FIXTURES)
def test_mapping_round_trip(filename):
    data = load_json(EXAMPLES / filename)

    mapping = EventLogMapping.model_validate(data)

    restored = EventLogMapping.model_validate_json(
        mapping.model_dump_json(exclude_unset=True)
    )

    assert restored == mapping


def test_omitted_optional_selector(payload, schema_validator):
    payload["field_mapping"].pop("resource_id", None)

    mapping = EventLogMapping.model_validate(payload)

    assert mapping.field_mapping.resource_id is None

    output = mapping.to_contract_dict()

    assert "resource_id" not in output["field_mapping"]

    schema_validator.validate(output)


def test_nullable_source_timezone(payload, schema_validator):
    payload["source_timezone"] = None

    mapping = EventLogMapping.model_validate(payload)

    assert mapping.to_contract_dict()["source_timezone"] is None

    schema_validator.validate(mapping.to_contract_dict())


@pytest.mark.parametrize(
    ("section", "field"),
    [
        ("field_mapping", "resource_id"),
        ("field_mapping", "event_id"),
        ("transformations", "csv"),
        ("transformations", "lifecycle_mapping"),
        ("transformations", "additional_null_markers"),
        ("transformations", "field_time_rules"),
        ("approval", "actor_ref"),
    ],
)
def test_explicit_null_rejected(
    payload,
    schema_validator,
    section,
    field,
):
    payload[section][field] = None

    assert not schema_validator.is_valid(payload)

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(payload)


def test_csv_requires_parsing_settings(payload):
    payload["transformations"].pop("csv")

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(payload)


def test_xes_rejects_csv_settings(payload):
    data = load_json(EXAMPLES / "xes_mapping.example.json")

    data["transformations"]["csv"] = deepcopy(
        payload["transformations"]["csv"]
    )

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(data)


@pytest.mark.parametrize(
    "field",
    ["case_id", "activity", "timestamp"],
)
def test_required_selectors(payload, field):
    payload["field_mapping"].pop(field)

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(payload)


def test_csv_rejects_xes_selector(payload):
    payload["field_mapping"]["activity"]["scope"] = (
        "xes_event_attribute"
    )

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(payload)


def test_xes_activity_rejects_trace_selector():
    data = load_json(EXAMPLES / "xes_mapping.example.json")

    data["field_mapping"]["activity"]["scope"] = (
        "xes_trace_attribute"
    )

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(data)


@pytest.mark.parametrize("value", [False, 1, "true", None])
def test_csv_header_requires_true(payload, value):
    data = deepcopy(payload["transformations"]["csv"])
    data["header"] = value

    with pytest.raises(ValidationError):
        CsvParsingSettings.model_validate(data)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("delimiter", ""),
        ("delimiter", ";;"),
        ("quotechar", "ab"),
        ("encoding", ""),
    ],
)
def test_invalid_csv_settings(payload, field, value):
    data = deepcopy(payload["transformations"]["csv"])
    data[field] = value

    with pytest.raises(ValidationError):
        CsvParsingSettings.model_validate(data)


def test_other_observed_requires_detail(payload):
    payload["timestamp_semantics"] = "other_observed"

    payload["transformations"].pop(
        "timestamp_semantics_detail",
        None,
    )

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(payload)


def test_other_observed_with_detail(payload, schema_validator):
    payload["timestamp_semantics"] = "other_observed"

    payload["transformations"]["timestamp_semantics_detail"] = (
        "Observed machine status update"
    )

    mapping = EventLogMapping.model_validate(payload)

    schema_validator.validate(mapping.to_contract_dict())


def test_duplicate_null_markers(payload):
    payload["transformations"]["additional_null_markers"] = [
        "MISSING",
        "MISSING",
    ]

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(payload)


def test_valid_null_markers(payload, schema_validator):
    payload["transformations"]["additional_null_markers"] = [
        "MISSING",
        "NOT_RECORDED",
    ]

    mapping = EventLogMapping.model_validate(payload)

    schema_validator.validate(mapping.to_contract_dict())


@pytest.mark.parametrize("data", [{}, {"timestamp_format": None}])
def test_invalid_field_time_rule(data):
    with pytest.raises(ValidationError):
        FieldTimeRule.model_validate(data)


@pytest.mark.parametrize(
    "data",
    [
        {"source_timezone": None},
        {"source_timezone": "Europe/Rome"},
        {"timestamp_format": "ISO8601"},
    ],
)
def test_valid_field_time_rule(data):
    rule = FieldTimeRule.model_validate(data)

    assert rule.model_dump(exclude_unset=True) == data


def test_arbitrary_code_is_not_a_supported_transformation(payload):
    payload["transformations"]["python_code"] = "return value"

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(payload)


def test_invalid_lifecycle_target(payload):
    payload["transformations"]["lifecycle_mapping"] = {
        "BEGIN": "unsupported",
    }

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("identifier_policy", "convert_to_integer"),
        ("null_policy", "guess"),
        ("ordering", "random"),
        ("correlation_rule", "automatic_guess"),
    ],
)
def test_invalid_transformation_policy(payload, field, value):
    payload["transformations"][field] = value

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(payload)


@pytest.mark.parametrize(
    "status",
    [ApprovalStatus.PROPOSED, ApprovalStatus.REJECTED],
)
def test_non_confirmed_mapping_is_representable(status):
    approval = MappingApproval(status=status)

    assert approval.status == status
    assert approval.approval_ref is None


@pytest.mark.parametrize(
    "field",
    [
        "mapping_id",
        "mapping_version",
        "input_sha256",
        "actor_ref",
        "confirmed_at",
        "approval_ref",
    ],
)
def test_confirmation_requires_all_references(payload, field):
    data = deepcopy(payload["approval"])
    data.pop(field)

    with pytest.raises(ValidationError):
        MappingApproval.model_validate(data)


def test_revision_mismatch_is_structurally_representable(payload):
    payload["approval"]["mapping_version"] = (
        payload["mapping_version"] + 1
    )

    mapping = EventLogMapping.model_validate(payload)

    assert mapping.approval.mapping_version != mapping.mapping_version


def test_source_hash_mismatch_is_structurally_representable(payload):
    original = payload["input_sha256"]

    payload["approval"]["input_sha256"] = (
        "a" * 64 if original != "a" * 64 else "b" * 64
    )

    mapping = EventLogMapping.model_validate(payload)

    assert mapping.approval.input_sha256 != mapping.input_sha256


def test_mapping_is_frozen(payload):
    mapping = EventLogMapping.model_validate(payload)

    with pytest.raises(ValidationError):
        mapping.mapping_version = 999


def test_nested_selector_is_frozen(payload):
    mapping = EventLogMapping.model_validate(payload)

    with pytest.raises(ValidationError):
        mapping.field_mapping.case_id.name = "modified"
