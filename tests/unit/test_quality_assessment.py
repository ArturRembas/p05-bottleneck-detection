"""Tests for deterministic canonical log quality assessment."""

import json
from pathlib import Path

import pytest

from core.models.event_log import CanonicalEventLog

from core.models.quality import (
    CanonicalField,
    MANDATORY_FIELDS,
)

from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)

from core.quality.assessment import (
    build_quality_report,
)

from core.quality.completeness import (
    assess_completeness,
)

from core.services.ingestion_service import (
    IngestionResult,
    IngestionStage,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples/event_logs"

OPTIONAL_VALUES = {
    "event_id": "E001",
    "activity_instance_id": "W01",
    "resource_id": "Welder-1",
    "lifecycle": "complete",
    "start_timestamp": "2026-10-01T07:50:00Z",
    "queue_entry": "2026-10-01T07:40:00Z",
}


def canonical_payload():

    return json.loads(
        (EXAMPLES / "canonical_log.json").read_text(
            encoding="utf-8"
        )
    )


def make_event(index=0, **overrides):

    event = {
        "case_id": "0007",
        "activity": "Cutting",
        "timestamp": "2026-10-01T08:00:00Z",
        "source_event_index": index,
    }

    event.update(overrides)

    return event


def make_ingestion(
    events,
    *,
    issues=(),
    metadata_overrides=None,
):

    metadata = canonical_payload()["metadata"]

    if metadata_overrides is not None:
        metadata.update(metadata_overrides)

    log = CanonicalEventLog.model_validate({
        "metadata": metadata,
        "events": events,
    })

    return IngestionResult(
        stage=IngestionStage.COMPLETED,
        source_event_count=len(events),
        canonical_log=log,
        diagnostics=ValidationResult(
            issues=tuple(issues)
        ),
    )


def by_field(entries):

    return {
        entry.field.value: entry
        for entry in entries
    }


# ---------------------------------------------------------
# Completeness
# ---------------------------------------------------------


def test_minimal_event_completeness():

    ingestion = make_ingestion([
        make_event(),
    ])

    entries = assess_completeness(
        ingestion.canonical_log
    )

    assert len(entries) == 9

    assert tuple(
        entry.field for entry in entries
    ) == tuple(CanonicalField)

    for entry in entries:

        assert entry.observation_count == 1

        if entry.field in MANDATORY_FIELDS:

            assert entry.present_count == 1
            assert entry.missing_count == 0
            assert entry.completeness_ratio == 1.0

        else:

            assert entry.present_count == 0
            assert entry.missing_count == 1
            assert entry.completeness_ratio == 0.0


def test_all_fields_present():

    ingestion = make_ingestion([
        make_event(**OPTIONAL_VALUES),
    ])

    entries = assess_completeness(
        ingestion.canonical_log
    )

    assert all(
        entry.present_count == 1
        and entry.missing_count == 0
        for entry in entries
    )


@pytest.mark.parametrize(
    ("field", "value"),
    list(OPTIONAL_VALUES.items()),
)
def test_partial_optional_field_completeness(
    field,
    value,
):

    ingestion = make_ingestion([
        make_event(0, **{field: value}),
        make_event(1),
    ])

    entries = by_field(
        assess_completeness(
            ingestion.canonical_log
        )
    )

    entry = entries[field]

    assert entry.observation_count == 2

    assert entry.present_count == 1

    assert entry.missing_count == 1

    assert entry.completeness_ratio == 0.5


def test_unknown_lifecycle_is_present():

    ingestion = make_ingestion([
        make_event(0, lifecycle="unknown"),
        make_event(1),
    ])

    entries = by_field(
        assess_completeness(
            ingestion.canonical_log
        )
    )

    assert entries["lifecycle"].present_count == 1

    assert entries["lifecycle"].missing_count == 1


def test_omitted_and_explicit_null_are_missing():

    ingestion = make_ingestion([
        make_event(0),
        make_event(1, resource_id=None),
    ])

    entries = by_field(
        assess_completeness(
            ingestion.canonical_log
        )
    )

    assert entries["resource_id"].present_count == 0

    assert entries["resource_id"].missing_count == 2


# ---------------------------------------------------------
# Quality report construction
# ---------------------------------------------------------


def test_distinct_case_and_activity_counts():

    ingestion = make_ingestion([
        make_event(0, case_id="0007", activity="Cutting"),
        make_event(1, case_id="7", activity="cutting"),
        make_event(2, case_id="0007", activity="Cutting"),
        make_event(3, case_id=" 0007", activity="cutting"),
    ])

    report = build_quality_report(ingestion)

    assert report.counts.input_event_count == 4

    assert report.counts.normalized_event_count == 4

    assert report.counts.excluded_event_count == 0

    assert report.counts.case_count == 3

    assert report.counts.activity_count == 2


def test_provenance_matches_canonical_metadata():

    ingestion = make_ingestion(
        [make_event()],
        metadata_overrides={
            "mapping_version": 3,
            "quality_report_ref": "quality-test-003",
        },
    )

    report = build_quality_report(ingestion)

    metadata = ingestion.canonical_log.metadata

    provenance = report.provenance

    assert provenance.quality_report_ref == (
        metadata.quality_report_ref
    )

    assert provenance.canonical_schema_version == (
        metadata.schema_version
    )

    assert provenance.input_sha256 == metadata.input_sha256

    assert provenance.source_format == metadata.source_format

    assert provenance.case_notion == metadata.case_notion

    assert provenance.mapping_id == metadata.mapping_id

    assert provenance.mapping_version == 3

    assert provenance.timestamp_semantics == (
        metadata.timestamp_semantics
    )


def test_ingestion_diagnostics_are_preserved():

    issues = (
        ValidationIssue(
            code="POTENTIAL_DUPLICATE_OBSERVATION",
            message="Synthetic duplicate warning.",
            severity="warning",
            location=("records", 1),
        ),
        ValidationIssue(
            code="TIMESTAMP_ORDER_AMBIGUITY",
            message="Synthetic ordering warning.",
            severity="warning",
            location=("records", 1),
        ),
    )

    ingestion = make_ingestion(
        [make_event(0), make_event(1)],
        issues=issues,
    )

    report = build_quality_report(ingestion)

    assert report.ingestion_diagnostics.issues == issues

    assert report.assessment_diagnostics.issues == ()

    assert report.counts.normalized_event_count == 2

    assert report.counts.excluded_event_count == 0


def test_absent_optional_fields_are_not_quality_errors():

    ingestion = make_ingestion([
        make_event(),
    ])

    report = build_quality_report(ingestion)

    assert report.assessment_diagnostics.issues == ()

    entries = by_field(report.field_completeness)

    assert entries["queue_entry"].completeness_ratio == 0.0


def test_equal_temporal_endpoints_remain_present():

    ingestion = make_ingestion([
        make_event(
            start_timestamp="2026-10-01T07:50:00Z",
            queue_entry="2026-10-01T07:50:00Z",
        ),
    ])

    report = build_quality_report(ingestion)

    entries = by_field(report.field_completeness)

    assert entries["start_timestamp"].present_count == 1

    assert entries["queue_entry"].present_count == 1


def test_contradictory_endpoints_remain_present():

    ingestion = make_ingestion([
        make_event(
            start_timestamp="2026-10-01T09:00:00Z",
            queue_entry="2026-10-01T09:30:00Z",
        ),
    ])

    report = build_quality_report(ingestion)

    entries = by_field(report.field_completeness)

    assert entries["start_timestamp"].present_count == 1

    assert entries["queue_entry"].present_count == 1

    # Presence is assessed independently of temporal
    # consistency, which is handled in WP-M2-04.3.


def test_assessment_is_deterministic_and_non_mutating():

    ingestion = make_ingestion([
        make_event(0),
        make_event(1, resource_id="Machine-1"),
    ])

    before = ingestion.model_dump_json()

    first = build_quality_report(ingestion)

    second = build_quality_report(ingestion)

    assert first == second

    assert first.model_dump_json() == (
        second.model_dump_json()
    )

    assert ingestion.model_dump_json() == before


# ---------------------------------------------------------
# Assessment boundary
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "stage",
    [
        IngestionStage.INPUT_VALIDATION,
        IngestionStage.CONFIRMATION,
        IngestionStage.AUTHORIZATION,
        IngestionStage.SOURCE_READING,
        IngestionStage.NORMALIZATION,
    ],
)
def test_failed_ingestion_cannot_produce_quality_report(
    stage,
):

    result = IngestionResult(
        stage=stage,
        source_event_count=(
            2
            if stage == IngestionStage.NORMALIZATION
            else None
        ),
        diagnostics=ValidationResult(
            issues=(
                ValidationIssue(
                    code="SYNTHETIC_INGESTION_FAILURE",
                    message="Synthetic failure.",
                ),
            )
        ),
    )

    with pytest.raises(
        ValueError,
        match="successful ingestion",
    ):

        build_quality_report(result)


@pytest.mark.parametrize(
    "invalid_input",
    [None, {}, "invalid"],
)
def test_invalid_assessment_input(invalid_input):

    with pytest.raises(TypeError):

        build_quality_report(invalid_input)


# ---------------------------------------------------------
# Temporal consistency — WP-M2-04.3
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "expected_codes"),
    [
        (
            {
                "start_timestamp": "2026-10-01T07:50:00Z",
                "queue_entry": "2026-10-01T07:40:00Z",
            },
            (),
        ),
        (
            {
                "start_timestamp": "2026-10-01T08:00:00Z",
                "queue_entry": "2026-10-01T08:00:00Z",
            },
            (),
        ),
        (
            {
                "start_timestamp": "2026-10-01T07:50:00Z",
                "queue_entry": "2026-10-01T07:55:00Z",
            },
            ("QUEUE_ENTRY_AFTER_START",),
        ),
        (
            {
                "start_timestamp": "2026-10-01T08:15:00Z",
                "queue_entry": "2026-10-01T07:40:00Z",
            },
            ("COMPLETION_BEFORE_START",),
        ),
        (
            {
                "start_timestamp": "2026-10-01T08:15:00Z",
                "queue_entry": "2026-10-01T08:30:00Z",
            },
            (
                "QUEUE_ENTRY_AFTER_START",
                "COMPLETION_BEFORE_START",
                "QUEUE_ENTRY_AFTER_COMPLETION",
            ),
        ),
        (
            {
                "queue_entry": "2026-10-01T08:15:00Z",
            },
            ("QUEUE_ENTRY_AFTER_COMPLETION",),
        ),
        (
            {
                "queue_entry": "2026-10-01T07:30:00Z",
            },
            (),
        ),
        (
            {
                "start_timestamp": "2026-10-01T07:30:00Z",
            },
            (),
        ),
        (
            {},
            (),
        ),
    ],
)
def test_temporal_inline_endpoint_consistency(
    overrides,
    expected_codes,
):

    ingestion = make_ingestion([
        make_event(**overrides),
    ])

    before = ingestion.model_dump_json()

    report = build_quality_report(ingestion)

    assert tuple(
        issue.code
        for issue in report.assessment_diagnostics.issues
    ) == expected_codes

    assert report.assessment_diagnostics.is_valid

    assert report.counts.normalized_event_count == 1

    assert report.counts.excluded_event_count == 0

    assert ingestion.model_dump_json() == before


@pytest.mark.parametrize(
    "semantics",
    ["start", "unknown", "other_observed"],
)
def test_temporal_non_completion_semantics(semantics):

    ingestion = make_ingestion(
        [
            make_event(
                start_timestamp="2026-10-01T08:15:00Z",
                queue_entry="2026-10-01T08:30:00Z",
            )
        ],
        metadata_overrides={
            "timestamp_semantics": semantics,
        },
    )

    report = build_quality_report(ingestion)

    assert tuple(
        issue.code
        for issue in report.assessment_diagnostics.issues
    ) == ("QUEUE_ENTRY_AFTER_START",)


@pytest.mark.parametrize(
    ("lifecycle", "expected_codes"),
    [
        (
            "complete",
            ("COMPLETION_BEFORE_START",),
        ),
        ("start", ()),
        ("queue_entry", ()),
        ("unknown", ()),
        ("other", ()),
        (None, ()),
    ],
)
def test_temporal_lifecycle_semantics(
    lifecycle,
    expected_codes,
):

    ingestion = make_ingestion(
        [
            make_event(
                lifecycle=lifecycle,
                start_timestamp="2026-10-01T08:15:00Z",
            )
        ],
        metadata_overrides={
            "timestamp_semantics": "lifecycle",
        },
    )

    report = build_quality_report(ingestion)

    assert tuple(
        issue.code
        for issue in report.assessment_diagnostics.issues
    ) == expected_codes


@pytest.mark.parametrize(
    "lifecycle",
    ["start", "queue_entry", "unknown", "other"],
)
def test_temporal_ambiguous_completion_lifecycle(
    lifecycle,
):

    ingestion = make_ingestion([
        make_event(
            lifecycle=lifecycle,
            start_timestamp="2026-10-01T08:15:00Z",
        ),
    ])

    report = build_quality_report(ingestion)

    assert tuple(
        issue.code
        for issue in report.assessment_diagnostics.issues
    ) == ("COMPLETION_LIFECYCLE_AMBIGUITY",)

    assert report.assessment_diagnostics.is_valid


def test_temporal_explicit_completion_lifecycle():

    ingestion = make_ingestion([
        make_event(
            lifecycle="complete",
            start_timestamp="2026-10-01T08:15:00Z",
        ),
    ])

    report = build_quality_report(ingestion)

    assert tuple(
        issue.code
        for issue in report.assessment_diagnostics.issues
    ) == ("COMPLETION_BEFORE_START",)


def test_temporal_diagnostics_preserve_source_index():

    ingestion = make_ingestion([
        make_event(
            7,
            start_timestamp="2026-10-01T07:30:00Z",
        ),
        make_event(
            2,
            start_timestamp="2026-10-01T08:15:00Z",
            queue_entry="2026-10-01T07:40:00Z",
        ),
    ])

    report = build_quality_report(ingestion)

    issue, = report.assessment_diagnostics.issues

    assert issue.code == "COMPLETION_BEFORE_START"

    assert issue.location == (
        "records",
        2,
        "start_timestamp",
    )

    assert issue.severity.value == "warning"


def test_temporal_diagnostics_remain_separate():

    ingestion_issue = ValidationIssue(
        code="TIMESTAMP_ORDER_AMBIGUITY",
        message="Synthetic ordering warning.",
        severity="warning",
        location=("records", 0),
    )

    ingestion = make_ingestion(
        [
            make_event(
                start_timestamp="2026-10-01T07:50:00Z",
                queue_entry="2026-10-01T07:55:00Z",
            ),
        ],
        issues=(ingestion_issue,),
    )

    report = build_quality_report(ingestion)

    assert report.ingestion_diagnostics.issues == (
        ingestion_issue,
    )

    issue, = report.assessment_diagnostics.issues

    assert issue.code == "QUEUE_ENTRY_AFTER_START"

    entries = by_field(report.field_completeness)

    assert entries["start_timestamp"].present_count == 1
    assert entries["queue_entry"].present_count == 1


def test_temporal_no_implicit_lifecycle_pairing():

    ingestion = make_ingestion(
        [
            make_event(
                0,
                lifecycle="start",
                activity_instance_id="W01",
                timestamp="2026-10-01T08:15:00Z",
            ),
            make_event(
                1,
                lifecycle="complete",
                activity_instance_id="W01",
                timestamp="2026-10-01T08:00:00Z",
            ),
        ],
        metadata_overrides={
            "timestamp_semantics": "lifecycle",
        },
    )

    report = build_quality_report(ingestion)

    # This checkpoint does not correlate separate
    # lifecycle observations or derive their intervals.

    assert report.assessment_diagnostics.issues == ()

    assert report.counts.normalized_event_count == 2

    assert report.counts.excluded_event_count == 0


def test_temporal_diagnostics_are_deterministic():

    ingestion = make_ingestion([
        make_event(
            0,
            start_timestamp="2026-10-01T08:15:00Z",
            queue_entry="2026-10-01T08:30:00Z",
        ),
        make_event(
            1,
            start_timestamp="2026-10-01T07:30:00Z",
            queue_entry="2026-10-01T07:45:00Z",
        ),
    ])

    first = build_quality_report(ingestion)

    second = build_quality_report(ingestion)

    assert first == second

    assert first.model_dump_json() == (
        second.model_dump_json()
    )

    assert len(first.assessment_diagnostics.issues) == 4
