"""Unit tests for shared P05 domain types."""

from datetime import datetime, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

from core.models.common import (
    ApprovalStatus,
    DomainModel,
    Lifecycle,
    NonBlankString,
    NonNegativeInteger,
    PositiveInteger,
    SelectorScope,
    SHA256Hex,
    SourceFormat,
    TimestampSemantics,
    UtcTimestamp,
)


@pytest.mark.parametrize(
    ("enum_type", "expected"),
    [
        (SourceFormat, {"csv", "xes"}),
        (
            TimestampSemantics,
            {
                "completion",
                "start",
                "lifecycle",
                "other_observed",
                "unknown",
            },
        ),
        (
            Lifecycle,
            {"start", "complete", "queue_entry", "other", "unknown"},
        ),
        (
            SelectorScope,
            {
                "csv_column",
                "xes_trace_attribute",
                "xes_event_attribute",
            },
        ),
        (ApprovalStatus, {"proposed", "rejected", "confirmed"}),
    ],
)
def test_enum_contract(enum_type, expected):
    assert {item.value for item in enum_type} == expected


@pytest.mark.parametrize(
    "value",
    ["0007", "NA", "NULL", "nan", " A01 "],
)
def test_non_blank_preserves_value(value):
    adapter = TypeAdapter(NonBlankString)
    assert adapter.validate_python(value) == value


@pytest.mark.parametrize(
    "value",
    ["", " ", "\t\n", None, 7, True],
)
def test_non_blank_rejects_invalid_values(value):
    with pytest.raises(ValidationError):
        TypeAdapter(NonBlankString).validate_python(value)


@pytest.mark.parametrize("value", ["a" * 64, "A" * 64])
def test_valid_sha256(value):
    assert TypeAdapter(SHA256Hex).validate_python(value) == value


@pytest.mark.parametrize(
    "value",
    ["a" * 63, "a" * 65, "g" * 64, None, 123],
)
def test_invalid_sha256(value):
    with pytest.raises(ValidationError):
        TypeAdapter(SHA256Hex).validate_python(value)


@pytest.mark.parametrize("value", [1, 2, 100])
def test_positive_integer(value):
    assert TypeAdapter(PositiveInteger).validate_python(value) == value


@pytest.mark.parametrize(
    "value",
    [0, -1, True, "1", 1.0],
)
def test_invalid_positive_integer(value):
    with pytest.raises(ValidationError):
        TypeAdapter(PositiveInteger).validate_python(value)


@pytest.mark.parametrize("value", [0, 1, 100])
def test_non_negative_integer(value):
    assert (
        TypeAdapter(NonNegativeInteger).validate_python(value)
        == value
    )


@pytest.mark.parametrize(
    "value",
    [-1, True, "0", 0.0],
)
def test_invalid_non_negative_integer(value):
    with pytest.raises(ValidationError):
        TypeAdapter(NonNegativeInteger).validate_python(value)


@pytest.mark.parametrize(
    "value",
    [
        "2026-10-01T08:00:00Z",
        "2026-10-01T08:00:00+00:00",
        datetime(2026, 10, 1, 8, tzinfo=timezone.utc),
    ],
)
def test_valid_utc_timestamp(value):
    result = TypeAdapter(UtcTimestamp).validate_python(value)

    assert result == datetime(
        2026, 10, 1, 8, tzinfo=timezone.utc
    )


@pytest.mark.parametrize(
    "value",
    [
        "2026-10-01T08:00:00.123456Z",
        "2026-10-01T08:00:00.123456000Z",
    ],
)
def test_lossless_fractional_precision(value):
    result = TypeAdapter(UtcTimestamp).validate_python(value)

    assert result.microsecond == 123456


@pytest.mark.parametrize(
    "value",
    [
        "2026-10-01T10:00:00+02:00",
        "2026-10-01T08:00:00",
        "2026-10-01T08:00:00-00:00",
        "2026-02-30T08:00:00Z",
        "2026-10-01T08:00:00.123456789Z",
        "invalid",
        datetime(2026, 10, 1, 8),
        1790841600,
        None,
    ],
)
def test_invalid_canonical_timestamp(value):
    with pytest.raises(ValidationError):
        TypeAdapter(UtcTimestamp).validate_python(value)


class ExampleModel(DomainModel):
    identifier: NonBlankString


def test_domain_model_forbids_unknown_fields():
    with pytest.raises(ValidationError):
        ExampleModel(
            identifier="0007",
            unexpected="value",
        )


def test_domain_model_validates_assignment():
    model = ExampleModel(identifier="0007")

    with pytest.raises(ValidationError):
        model.identifier = ""

    assert model.identifier == "0007"


def test_domain_model_preserves_whitespace():
    model = ExampleModel(identifier=" A01 ")

    assert model.identifier == " A01 "
