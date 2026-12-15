"""Tests for deterministic lexical and lifecycle normalization."""

import json
from pathlib import Path

import pytest

from core.ingestion.csv_reader import CsvReader
from core.ingestion.value_normalizer import (
    LifecycleNormalization,
    ValueNormalizationError,
    normalize_lifecycle,
    normalize_text,
)
from core.models.common import Lifecycle
from core.models.mapping import EventLogMapping


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "event_logs"


# ---------------------------------------------------------------------
# Missing-value and identifier normalization
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "0007",
        "NA",
        "NULL",
        "nan",
        "None",
        "0",
        "001.0",
        " A01 ",
        "Cutting",
        "Ébauche",
    ],
)
def test_significant_source_values_are_preserved(value):

    assert normalize_text(value) == value


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        " ",
        "\t",
        "\r\n",
        " \t\n ",
    ],
)
def test_empty_or_blank_values_are_missing(value):

    assert normalize_text(value) is None


@pytest.mark.parametrize(
    "value",
    [
        7,
        0,
        True,
        1.5,
        b"0007",
    ],
)
def test_non_string_source_values_are_rejected(value):

    with pytest.raises(ValueNormalizationError) as exc:
        normalize_text(value)

    assert exc.value.code == "INVALID_SOURCE_VALUE_TYPE"


@pytest.mark.parametrize(
    "value",
    ["NA", "NULL", "nan"],
)
def test_explicit_null_markers(value):

    assert normalize_text(
        value,
        additional_null_markers=("NA", "NULL", "nan"),
    ) is None


@pytest.mark.parametrize(
    "value",
    ["na", "Na", " NA", "NA ", "NULL "],
)
def test_null_marker_matching_is_exact(value):

    assert normalize_text(
        value,
        additional_null_markers=("NA", "NULL"),
    ) == value


def test_empty_marker_collection_does_not_change_values():

    assert normalize_text(
        "NA",
        additional_null_markers=(),
    ) == "NA"


# ---------------------------------------------------------------------
# Explicit lifecycle normalization
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("BEGIN", Lifecycle.START),
        ("END", Lifecycle.COMPLETE),
        ("ARRIVAL", Lifecycle.QUEUE_ENTRY),
        ("PAUSED", Lifecycle.OTHER),
        ("UNCLASSIFIED", Lifecycle.UNKNOWN),
    ],
)
def test_declared_lifecycle_mapping(source, expected):

    rules = {
        source: expected,
    }

    result = normalize_lifecycle(
        source,
        lifecycle_mapping=rules,
    )

    assert result.value == expected
    assert result.status == "mapped"


@pytest.mark.parametrize(
    "value",
    [None, "", "   "],
)
def test_missing_lifecycle(value):

    result = normalize_lifecycle(
        value,
        lifecycle_mapping={
            "BEGIN": Lifecycle.START,
        },
    )

    assert result.value is None
    assert result.status == "missing"


def test_lifecycle_null_marker_precedes_mapping():

    result = normalize_lifecycle(
        "NA",
        lifecycle_mapping={
            "NA": Lifecycle.COMPLETE,
        },
        additional_null_markers=("NA",),
    )

    assert result.value is None
    assert result.status == "missing"


@pytest.mark.parametrize(
    "value",
    ["begin", " BEGIN", "BEGIN ", "FINISHED"],
)
def test_unmapped_lifecycle_is_unknown(value):

    result = normalize_lifecycle(
        value,
        lifecycle_mapping={
            "BEGIN": Lifecycle.START,
        },
    )

    assert result.value == Lifecycle.UNKNOWN
    assert result.status == "unmapped"


@pytest.mark.parametrize(
    "value",
    [
        "start",
        "complete",
        "queue_entry",
        "other",
        "unknown",
    ],
)
def test_no_implicit_canonical_lifecycle_mapping(value):

    result = normalize_lifecycle(value)

    assert result.value == Lifecycle.UNKNOWN
    assert result.status == "unmapped"


def test_empty_lifecycle_mapping():

    result = normalize_lifecycle(
        "END",
        lifecycle_mapping={},
    )

    assert result.value == Lifecycle.UNKNOWN
    assert result.status == "unmapped"


def test_invalid_lifecycle_target():

    with pytest.raises(ValueNormalizationError) as exc:

        normalize_lifecycle(
            "END",
            lifecycle_mapping={
                "END": "unsupported",
            },
        )

    assert exc.value.code == "INVALID_LIFECYCLE_TARGET"


def test_lifecycle_result_is_immutable():

    result = LifecycleNormalization(
        value=Lifecycle.START,
        status="mapped",
    )

    with pytest.raises(AttributeError):
        result.value = Lifecycle.COMPLETE


# ---------------------------------------------------------------------
# Integration with original fixtures and mapping models
# ---------------------------------------------------------------------


def test_original_vc17_identifier_preservation():

    payload = json.loads(
        (
            EXAMPLES / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    mapping = EventLogMapping.model_validate(payload)

    source = (
        EXAMPLES / "mapping_source.csv"
    ).read_bytes()

    result = CsvReader().read(
        source,
        csv_settings=mapping.transformations.csv,
    )

    assert result.is_readable

    record = result.raw_log.records[0]

    attribute = record.select(
        mapping.field_mapping.case_id
    )

    assert attribute is not None

    normalized = normalize_text(
        attribute.value,
        additional_null_markers=(
            mapping.transformations.additional_null_markers
        ),
    )

    assert normalized == "0007"


def test_explicit_mapping_model_lifecycle_rules():

    payload = json.loads(
        (
            EXAMPLES / "xes_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    mapping = EventLogMapping.model_validate(payload)

    result = normalize_lifecycle(
        "complete",
        lifecycle_mapping=(
            mapping.transformations.lifecycle_mapping
        ),
        additional_null_markers=(
            mapping.transformations.additional_null_markers
        ),
    )

    assert result.value == Lifecycle.COMPLETE
    assert result.status == "mapped"


def test_declared_null_markers_from_mapping():

    payload = json.loads(
        (
            EXAMPLES / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    payload["approval"] = {"status": "proposed"}

    payload["transformations"]["additional_null_markers"] = [
        "NOT_AVAILABLE"
    ]

    mapping = EventLogMapping.model_validate(payload)

    markers = mapping.transformations.additional_null_markers

    assert normalize_text(
        "NOT_AVAILABLE",
        additional_null_markers=markers,
    ) is None

    assert normalize_text(
        "NA",
        additional_null_markers=markers,
    ) == "NA"
