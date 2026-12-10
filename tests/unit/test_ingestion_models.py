"""Unit tests for intermediate source-reading models."""

import pytest
from pydantic import ValidationError

from core.models.ingestion import (
    RawAttribute,
    RawEventLog,
    RawEventRecord,
    SourceReadResult,
)
from core.models.mapping import FieldSelector
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)


SOURCE_HASH = "a" * 64


def csv_record(index=0):
    return RawEventRecord(
        source_event_index=index,
        csv_attributes=[
            RawAttribute(
                name="Order_ID",
                value="0007",
            ),
            RawAttribute(
                name="Operation",
                value="Cutting",
            ),
        ],
    )


def xes_record(
    index=0,
    trace_index=0,
    case_id="P001",
):
    return RawEventRecord(
        source_event_index=index,
        source_trace_index=trace_index,

        xes_trace_attributes=[
            RawAttribute(
                name="concept:name",
                value=case_id,
                xes_type="string",
            ),
        ],

        xes_event_attributes=[
            RawAttribute(
                name="concept:name",
                value="Cutting",
                xes_type="string",
            ),
            RawAttribute(
                name="time:timestamp",
                value="2026-10-01T10:00:00+02:00",
                xes_type="date",
            ),
        ],
    )


def csv_log(records=None):
    if records is None:
        records = [csv_record()]

    return RawEventLog(
        input_sha256=SOURCE_HASH,
        source_format="csv",
        csv_columns=["Order_ID", "Operation"],
        records=records,
    )


def xes_log(records=None, trace_count=1):
    if records is None:
        records = [xes_record()]

    return RawEventLog(
        input_sha256=SOURCE_HASH,
        source_format="xes",
        records=records,
        trace_count=trace_count,
    )


@pytest.mark.parametrize(
    "value",
    [
        "0007",
        "NA",
        "NULL",
        "nan",
        "",
        "   ",
        " A01 ",
        "2026-10-01T10:00:00+02:00",
    ],
)
def test_raw_attribute_preserves_value(value):
    attribute = RawAttribute(
        name="Source",
        value=value,
    )

    assert attribute.value == value


@pytest.mark.parametrize(
    "value",
    [None, 7, True, 1.5],
)
def test_raw_attribute_rejects_non_string(value):
    with pytest.raises(ValidationError):
        RawAttribute(
            name="Source",
            value=value,
        )


@pytest.mark.parametrize(
    "name",
    ["", " ", "\t"],
)
def test_invalid_attribute_name(name):
    with pytest.raises(ValidationError):
        RawAttribute(
            name=name,
            value="example",
        )


def test_csv_selector_preserves_identifier():
    selector = FieldSelector(
        scope="csv_column",
        name="Order_ID",
    )

    attribute = csv_record().select(selector)

    assert attribute.value == "0007"


def test_xes_trace_and_event_scopes_are_distinct():
    record = xes_record()

    trace_selector = FieldSelector(
        scope="xes_trace_attribute",
        name="concept:name",
    )

    event_selector = FieldSelector(
        scope="xes_event_attribute",
        name="concept:name",
    )

    assert record.select(trace_selector).value == "P001"

    assert record.select(event_selector).value == "Cutting"


def test_xes_timestamp_preserved_without_normalization():
    selector = FieldSelector(
        scope="xes_event_attribute",
        name="time:timestamp",
    )

    attribute = xes_record().select(selector)

    assert attribute.value == (
        "2026-10-01T10:00:00+02:00"
    )

    assert attribute.xes_type == "date"


def test_missing_selector_returns_none():
    selector = FieldSelector(
        scope="csv_column",
        name="Unknown",
    )

    assert csv_record().select(selector) is None


def test_duplicate_attribute_rejected():
    attributes = [
        RawAttribute(name="ID", value="001"),
        RawAttribute(name="ID", value="002"),
    ]

    with pytest.raises(
        ValidationError,
        match="Duplicate attribute",
    ):
        RawEventRecord(
            source_event_index=0,
            csv_attributes=attributes,
        )


def test_csv_attribute_cannot_declare_xes_type():
    with pytest.raises(ValidationError):
        RawEventRecord(
            source_event_index=0,
            csv_attributes=[
                RawAttribute(
                    name="ID",
                    value="001",
                    xes_type="string",
                )
            ],
        )


def test_xes_attribute_requires_type():
    with pytest.raises(ValidationError):
        RawEventRecord(
            source_event_index=0,
            source_trace_index=0,
            xes_event_attributes=[
                RawAttribute(
                    name="concept:name",
                    value="Cutting",
                )
            ],
        )


def test_xes_record_requires_trace_index():
    with pytest.raises(ValidationError):
        RawEventRecord(
            source_event_index=0,
            xes_event_attributes=[
                RawAttribute(
                    name="concept:name",
                    value="Cutting",
                    xes_type="string",
                )
            ],
        )


def test_mixed_source_record_is_rejected():
    with pytest.raises(ValidationError):
        RawEventRecord(
            source_event_index=0,
            source_trace_index=0,
            csv_attributes=csv_record().csv_attributes,
        )


def test_empty_csv_record_is_rejected():
    with pytest.raises(ValidationError):
        RawEventRecord(source_event_index=0)


def test_empty_xes_observation_is_representable():
    record = RawEventRecord(
        source_event_index=0,
        source_trace_index=0,
    )

    assert record.xes_event_attributes == ()


def test_valid_csv_log():
    log = csv_log(
        [csv_record(0), csv_record(1)]
    )

    assert log.event_count == 2

    assert log.source_format == "csv"


def test_header_only_csv_is_representable():
    log = csv_log(records=[])

    assert log.event_count == 0


def test_valid_xes_log():
    log = xes_log(
        records=[
            xes_record(0, 0),
            xes_record(1, 0),
            xes_record(2, 1, "P002"),
        ],
        trace_count=2,
    )

    assert log.event_count == 3
    assert log.trace_count == 2


def test_empty_xes_log_is_representable():
    log = xes_log(
        records=[],
        trace_count=0,
    )

    assert log.event_count == 0


@pytest.mark.parametrize(
    "indices",
    [
        [1],
        [0, 0],
        [0, 2],
        [1, 0],
    ],
)
def test_invalid_event_traversal_indices(indices):
    with pytest.raises(
        ValidationError,
        match="traversal order",
    ):
        csv_log(
            [csv_record(index) for index in indices]
        )


def test_duplicate_csv_columns():
    with pytest.raises(ValidationError):
        RawEventLog(
            input_sha256=SOURCE_HASH,
            source_format="csv",
            csv_columns=["ID", "ID"],
            records=[],
        )


def test_missing_csv_columns():
    with pytest.raises(ValidationError):
        RawEventLog(
            input_sha256=SOURCE_HASH,
            source_format="csv",
            records=[],
        )


def test_csv_column_mismatch():
    with pytest.raises(ValidationError):
        RawEventLog(
            input_sha256=SOURCE_HASH,
            source_format="csv",
            csv_columns=["Unknown"],
            records=[csv_record()],
        )


def test_csv_log_rejects_xes_record():
    with pytest.raises(ValidationError):
        csv_log(records=[xes_record()])


def test_xes_log_rejects_csv_record():
    with pytest.raises(ValidationError):
        xes_log(records=[csv_record()])


def test_csv_log_rejects_trace_count():
    with pytest.raises(ValidationError):
        RawEventLog(
            input_sha256=SOURCE_HASH,
            source_format="csv",
            csv_columns=["ID"],
            records=[],
            trace_count=1,
        )


def test_xes_log_rejects_csv_columns():
    with pytest.raises(ValidationError):
        RawEventLog(
            input_sha256=SOURCE_HASH,
            source_format="xes",
            csv_columns=["ID"],
            records=[],
            trace_count=0,
        )


def test_xes_log_requires_trace_count():
    with pytest.raises(ValidationError):
        RawEventLog(
            input_sha256=SOURCE_HASH,
            source_format="xes",
            records=[],
        )


def test_xes_trace_index_out_of_bounds():
    with pytest.raises(ValidationError):
        xes_log(
            records=[xes_record(0, 1)],
            trace_count=1,
        )


def test_xes_trace_order_is_preserved():
    with pytest.raises(
        ValidationError,
        match="Source traces must follow traversal order",
    ):
        xes_log(
            records=[
                xes_record(0, 1),
                xes_record(1, 0),
            ],
            trace_count=2,
        )


def test_inconsistent_trace_attributes():
    with pytest.raises(
        ValidationError,
        match="Inconsistent attributes",
    ):
        xes_log(
            records=[
                xes_record(0, 0, "P001"),
                xes_record(1, 0, "P002"),
            ],
        )


def test_raw_models_are_frozen():
    log = csv_log()

    with pytest.raises(ValidationError):
        log.records = ()

    with pytest.raises(ValidationError):
        log.records[0].source_event_index = 99

    with pytest.raises(ValidationError):
        log.records[0].csv_attributes[0].value = "modified"


def test_raw_log_json_round_trip():
    original = xes_log()

    restored = RawEventLog.model_validate_json(
        original.model_dump_json()
    )

    assert restored == original


def test_successful_read_result():
    result = SourceReadResult(
        raw_log=csv_log(),
        diagnostics=ValidationResult(),
    )

    assert result.is_readable


def test_readable_source_with_warning():
    result = SourceReadResult(
        raw_log=csv_log(records=[]),
        diagnostics=ValidationResult(
            issues=[
                ValidationIssue(
                    code="EMPTY_SOURCE",
                    message="No event records.",
                    severity="warning",
                )
            ]
        ),
    )

    assert result.is_readable

    assert result.raw_log.event_count == 0


def test_failed_read_result():
    result = SourceReadResult(
        diagnostics=ValidationResult(
            issues=[
                ValidationIssue(
                    code="SOURCE_PARSE_ERROR",
                    message="Unable to parse source.",
                )
            ]
        ),
    )

    assert not result.is_readable

    assert result.raw_log is None


def test_missing_log_without_error_is_rejected():
    with pytest.raises(ValidationError):
        SourceReadResult(
            diagnostics=ValidationResult()
        )


def test_blocking_error_with_log_is_rejected():
    with pytest.raises(ValidationError):
        SourceReadResult(
            raw_log=csv_log(),
            diagnostics=ValidationResult(
                issues=[
                    ValidationIssue(
                        code="SOURCE_PARSE_ERROR",
                        message="Unable to parse source.",
                    )
                ]
            ),
        )
