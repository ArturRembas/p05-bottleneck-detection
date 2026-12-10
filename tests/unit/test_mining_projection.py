"""Canonical DataFrame projection verification for WP-M2-05."""

import csv
import io
import runpy

from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from core.mining.projection import (
    ACTIVITY_COLUMN,
    CASE_COLUMN,
    PROJECTION_COLUMNS,
    SOURCE_INDEX_COLUMN,
    TIMESTAMP_COLUMN,
    TIMESTAMP_DTYPE,
    project_canonical_log,
)


ROOT = Path(__file__).resolve().parents[2]

T0 = "2026-10-01T08:00:00Z"

T1 = "2026-10-01T09:00:00Z"

T2 = "2026-10-01T10:00:00Z"


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests"
            / "integration"
            / "test_ingestion_acceptance.py"
        )
    )


def canonical_log(helpers, rows, optional_fields=()):

    buffer = io.StringIO(newline="")

    writer = csv.writer(
        buffer,
        lineterminator="\n",
    )

    writer.writerow((
        "case_id",
        "activity",
        "timestamp",
        *optional_fields,
    ))

    writer.writerows(rows)

    source = buffer.getvalue().encode("utf-8")

    mapping = helpers["make_mapping"](
        source,
        source_format="csv",
        optional_fields=optional_fields,
        semantics="completion",
    )

    service = helpers["make_service"](mapping)

    result = service.ingest(
        source,
        mapping,
        authorization_ref=helpers["AUTH_REF"],
        quality_report_ref=helpers["QUALITY_REF"],
    )

    assert result.is_successful, (
        result.diagnostics.model_dump_json()
    )

    assert result.canonical_log is not None

    return result.canonical_log


def assert_projection_matches_log(frame, log):

    expected = sorted(
        log.events,
        key=lambda event: (
            event.case_id,
            event.timestamp,
            event.source_event_index,
        ),
    )

    assert len(frame) == len(expected)

    assert tuple(frame.columns) == PROJECTION_COLUMNS

    assert frame.index.tolist() == list(
        range(len(expected))
    )

    for row, event in zip(
        frame.itertuples(
            index=False,
            name=None,
        ),
        expected,
        strict=True,
    ):

        case_id, activity, timestamp, index = row

        assert case_id == event.case_id

        assert activity == event.activity

        assert timestamp.to_pydatetime() == event.timestamp

        assert type(index) is int

        assert index == event.source_event_index


# =========================================================
# PROJECTION SCHEMA AND IDENTITY
# =========================================================


def test_projection_schema(helpers):

    log = canonical_log(
        helpers,
        [
            ("0007", "Cutting", T0),
            ("0007", "Welding", T1),
        ],
    )

    frame = project_canonical_log(log)

    assert isinstance(frame, pd.DataFrame)

    assert tuple(frame.columns) == (
        "case:concept:name",
        "concept:name",
        "time:timestamp",
        "source_event_index",
    )

    assert str(frame[TIMESTAMP_COLUMN].dtype) == (
        TIMESTAMP_DTYPE
    )

    assert frame[CASE_COLUMN].dtype == object

    assert frame[ACTIVITY_COLUMN].dtype == object

    assert frame[SOURCE_INDEX_COLUMN].dtype == object

    assert_projection_matches_log(frame, log)


def test_preserves_case_and_activity_identifiers(helpers):

    log = canonical_log(
        helpers,
        [
            ("0007", "A, B", T0),
            ("0007", "Saldatura \u03b1", T1),
            ("7", "Inspection", T0),
            ("case|001", "A -> B", T0),
        ],
    )

    frame = project_canonical_log(log)

    assert set(frame[CASE_COLUMN]) == {
        "0007",
        "7",
        "case|001",
    }

    assert set(frame[ACTIVITY_COLUMN]) == {
        "A, B",
        "Saldatura \u03b1",
        "Inspection",
        "A -> B",
    }

    assert_projection_matches_log(frame, log)


def test_projection_contains_no_optional_attribute_columns(
    helpers,
):

    log = canonical_log(
        helpers,
        [
            (
                "0007",
                "Welding",
                T1,
                "M001",
                T0,
            ),
        ],
        optional_fields=(
            "resource_id",
            "start_timestamp",
        ),
    )

    frame = project_canonical_log(log)

    assert len(frame.columns) == 4

    assert "resource_id" not in frame.columns

    assert "start_timestamp" not in frame.columns

    assert_projection_matches_log(frame, log)


# =========================================================
# CANONICAL ORDER AND OBSERVATION CONSERVATION
# =========================================================


def test_canonical_case_and_timestamp_order(helpers):

    log = canonical_log(
        helpers,
        [
            ("0008", "B", T1),
            ("0007", "C", T2),
            ("0008", "A", T0),
            ("0007", "A", T0),
            ("0007", "B", T1),
        ],
    )

    frame = project_canonical_log(log)

    assert frame[SOURCE_INDEX_COLUMN].tolist() == [
        3, 4, 1, 2, 0,
    ]

    assert frame[CASE_COLUMN].tolist() == [
        "0007",
        "0007",
        "0007",
        "0008",
        "0008",
    ]

    assert_projection_matches_log(frame, log)


def test_equal_timestamps_preserve_source_tie_break(helpers):

    log = canonical_log(
        helpers,
        [
            ("0007", "Z", T0),
            ("0007", "A", T0),
            ("0007", "M", T1),
        ],
    )

    frame = project_canonical_log(log)

    assert frame[ACTIVITY_COLUMN].tolist() == [
        "Z", "A", "M",
    ]

    assert frame[SOURCE_INDEX_COLUMN].tolist() == [
        0, 1, 2,
    ]


def test_potential_duplicates_are_not_removed(helpers):

    log = canonical_log(
        helpers,
        [
            ("0007", "A", T0),
            ("0007", "A", T0),
            ("0007", "B", T1),
        ],
    )

    frame = project_canonical_log(log)

    assert len(frame) == 3

    assert frame[ACTIVITY_COLUMN].tolist() == [
        "A", "A", "B",
    ]

    assert frame[SOURCE_INDEX_COLUMN].tolist() == [
        0, 1, 2,
    ]

    assert_projection_matches_log(frame, log)


def test_singleton_log_projection(helpers):

    log = canonical_log(
        helpers,
        [
            ("0007", "Inspection", T0),
        ],
    )

    frame = project_canonical_log(log)

    assert frame.shape == (1, 4)

    assert_projection_matches_log(frame, log)


def test_projection_preserves_every_source_index(helpers):

    log = canonical_log(
        helpers,
        [
            ("0007", "C", T2),
            ("0007", "A", T0),
            ("0007", "B", T1),
            ("0008", "D", T0),
        ],
    )

    frame = project_canonical_log(log)

    assert set(frame[SOURCE_INDEX_COLUMN]) == {
        event.source_event_index
        for event in log.events
    }

    assert frame[SOURCE_INDEX_COLUMN].is_unique


# =========================================================
# TEMPORAL REPRESENTATION
# =========================================================


@pytest.mark.parametrize(
    "year",
    [1, 1600, 2026, 2500, 9999],
)
def test_wide_timestamp_domain(helpers, year):

    first = (
        f"{year:04d}-01-01T08:00:00.000001Z"
    )

    last = (
        f"{year:04d}-01-01T08:00:00.000004Z"
    )

    log = canonical_log(
        helpers,
        [
            ("0007", "A", first),
            ("0007", "B", last),
        ],
    )

    frame = project_canonical_log(log)

    assert str(frame[TIMESTAMP_COLUMN].dtype) == (
        "datetime64[us, UTC]"
    )

    assert not frame[TIMESTAMP_COLUMN].isna().any()

    timestamps = frame[TIMESTAMP_COLUMN].tolist()

    assert timestamps[0].microsecond == 1

    assert timestamps[1].microsecond == 4

    assert_projection_matches_log(frame, log)


def test_extreme_timestamps_within_same_case(helpers):

    first = "0001-01-01T00:00:00.000000Z"

    last = "9999-12-31T23:59:59.999999Z"

    log = canonical_log(
        helpers,
        [
            ("0007", "A", first),
            ("0007", "B", last),
        ],
    )

    frame = project_canonical_log(log)

    timestamps = frame[TIMESTAMP_COLUMN].tolist()

    assert timestamps[0].to_pydatetime() == (
        datetime.fromisoformat(first)
    )

    assert timestamps[1].to_pydatetime() == (
        datetime.fromisoformat(last)
    )

    assert_projection_matches_log(frame, log)


def test_equivalent_offsets_are_projected_as_utc(helpers):

    log = canonical_log(
        helpers,
        [
            (
                "0007",
                "A",
                "2026-10-01T10:00:00+02:00",
            ),
            (
                "0007",
                "B",
                "2026-10-01T03:00:00-05:00",
            ),
        ],
    )

    frame = project_canonical_log(log)

    timestamps = frame[TIMESTAMP_COLUMN].tolist()

    assert timestamps[0] == timestamps[1]

    assert timestamps[0].isoformat() == (
        "2026-10-01T08:00:00+00:00"
    )

    assert frame[ACTIVITY_COLUMN].tolist() == [
        "A", "B",
    ]

    assert_projection_matches_log(frame, log)


# =========================================================
# INDEPENDENCE AND DETERMINISM
# =========================================================


def test_projection_does_not_modify_canonical_log(helpers):

    log = canonical_log(
        helpers,
        [
            ("0007", "B", T1),
            ("0007", "A", T0),
        ],
    )

    before = log.model_dump_json()

    frame = project_canonical_log(log)

    frame.loc[0, ACTIVITY_COLUMN] = "Modified"

    frame.loc[0, CASE_COLUMN] = "Different case"

    frame.loc[0, SOURCE_INDEX_COLUMN] = 999

    assert log.model_dump_json() == before


def test_repeated_projections_are_identical(helpers):

    log = canonical_log(
        helpers,
        [
            ("0007", "A", T0),
            ("0007", "B", T1),
        ],
    )

    first = project_canonical_log(log)

    second = project_canonical_log(log)

    pd.testing.assert_frame_equal(
        first,
        second,
        check_dtype=True,
        check_exact=True,
    )

    assert first is not second


def test_projected_frames_are_independent(helpers):

    log = canonical_log(
        helpers,
        [
            ("0007", "A", T0),
            ("0007", "B", T1),
        ],
    )

    first = project_canonical_log(log)

    second = project_canonical_log(log)

    first.loc[0, ACTIVITY_COLUMN] = "Modified"

    assert second.loc[0, ACTIVITY_COLUMN] == "A"

    assert_projection_matches_log(second, log)


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        {},
        [],
        "not a canonical log",
        pd.DataFrame(),
    ],
)
def test_noncanonical_input_rejected(invalid):

    with pytest.raises(
        TypeError,
        match="Expected a validated CanonicalEventLog",
    ):

        project_canonical_log(invalid)
