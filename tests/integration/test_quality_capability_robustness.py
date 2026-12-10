"""Robustness tests and diagnostic probes for WP-M2-04.

Regression tests assert expected behavior.

Diagnostic probes characterize unresolved policies and trust
boundaries. Passing a probe does not establish that the observed
behavior is semantically correct or security-safe.
"""

import csv
import io
import json
import runpy

from pathlib import Path

import pytest

from core.models.capabilities import Capability
from core.models.mapping import EventLogMapping
from core.models.validation import ValidationResult

from core.services.quality_service import (
    assess_quality_and_capabilities,
)


ROOT = Path(__file__).resolve().parents[2]

RULE = "case_activity_instance"

REPORT_REF = "robustness-capability-001"

QUEUE = "2026-10-01T08:50:00Z"

START = "2026-10-01T09:00:00Z"

COMPLETE = "2026-10-01T09:15:00Z"

LIFECYCLE_MAPPING = {
    "queue_entry": "queue_entry",
    "start": "start",
    "complete": "complete",
}


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests/integration/test_ingestion_acceptance.py"
        )
    )


def row(
    *,
    case_id="P001",
    activity="Welding",
    timestamp=COMPLETE,
    **fields,
):

    return {
        "case_id": case_id,
        "activity": activity,
        "timestamp": timestamp,
        **fields,
    }


def inline(**overrides):

    values = {
        "queue_entry": QUEUE,
        "start_timestamp": START,
    }

    values.update(overrides)

    return row(**values)


def transition(
    lifecycle,
    timestamp,
    instance="W01",
    **overrides,
):

    return row(
        timestamp=timestamp,
        lifecycle=lifecycle,
        activity_instance_id=instance,
        **overrides,
    )


def make_source(rows):

    mandatory = (
        "case_id",
        "activity",
        "timestamp",
    )

    optional = tuple(
        sorted(
            {
                field
                for item in rows
                for field in item
            } - set(mandatory)
        )
    )

    buffer = io.StringIO(newline="")

    writer = csv.DictWriter(
        buffer,
        fieldnames=(*mandatory, *optional),
        lineterminator="\n",
    )

    writer.writeheader()

    writer.writerows(rows)

    return (
        buffer.getvalue().encode("utf-8"),
        optional,
    )


def ingest(
    helpers,
    rows,
    *,
    semantics="completion",
    correlation_rule=None,
):

    source, optional_fields = make_source(rows)

    mapping = helpers["make_mapping"](
        source,
        optional_fields=optional_fields,
        semantics=semantics,
        lifecycle_mapping=(
            LIFECYCLE_MAPPING
            if "lifecycle" in optional_fields
            else None
        ),
    )

    payload = mapping.to_contract_dict()

    if correlation_rule is not None:

        payload["transformations"][
            "correlation_rule"
        ] = correlation_rule

    mapping = EventLogMapping.model_validate(payload)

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

    assert result.mapping_context is not None

    assert result.source_event_count == len(rows)

    assert len(result.canonical_log.events) == len(rows)

    return result


def assess(ingestion):

    return assess_quality_and_capabilities(
        ingestion,
        capability_report_ref=REPORT_REF,
    )


def entry(result, capability):

    return next(
        item
        for item in result.capability_report.assessments
        if item.capability == capability
    )


def assert_evidence(
    result,
    capability,
    status,
    eligible,
    denominator,
):

    assessment = entry(result, capability)

    assert assessment.evidence_status == status

    assert assessment.coverage.eligible_count == eligible

    assert assessment.coverage.denominator == denominator

    assert not assessment.can_execute


def codes(diagnostics):

    return tuple(
        issue.code
        for issue in diagnostics.issues
    )


def snapshot(result):

    """Compact diagnostic representation for probe output."""

    capabilities = {}

    for name in (
        Capability.FREQUENCY_DFG,
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ):

        item = entry(result, name)

        capabilities[name.value] = {
            "status": item.evidence_status.value,
            "eligible_count": item.coverage.eligible_count,
            "denominator": item.coverage.denominator,
            "limitations": item.limitations,
        }

    return {
        "capabilities": capabilities,
        "ingestion_diagnostics": codes(
            result.quality_report.ingestion_diagnostics
        ),
        "assessment_diagnostics": codes(
            result.quality_report.assessment_diagnostics
        ),
        "occurrences": [
            {
                "indices": item.source_event_indices,
                "ambiguities": item.association_ambiguities,
                "processing_status": item.processing_status.value,
                "waiting_status": item.waiting_status.value,
            }
            for item in result.temporal_assessment.occurrences
        ],
    }


def emit_probe(name, **observations):

    print(
        "\n" + json.dumps(
            {
                "probe": name,
                **observations,
            },
            sort_keys=True,
            indent=2,
        )
    )


# =========================================================
# REGRESSION TESTS
# =========================================================


def test_concurrent_occurrences_remain_distinct(helpers):

    ingestion = ingest(
        helpers,
        [
            transition("queue_entry", QUEUE, "W01"),
            transition("queue_entry", QUEUE, "W02"),
            transition("start", START, "W01"),
            transition(
                "start",
                "2026-10-01T09:05:00Z",
                "W02",
            ),
            transition(COMPLETE_ROLE := "complete", COMPLETE, "W02"),
            transition(
                COMPLETE_ROLE,
                "2026-10-01T09:30:00Z",
                "W01",
            ),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    occurrences = {
        item.activity_instance_id: item
        for item in result.temporal_assessment.occurrences
    }

    assert set(occurrences) == {"W01", "W02"}

    assert occurrences["W01"].source_event_indices == (0, 2, 5)

    assert occurrences["W02"].source_event_indices == (1, 3, 4)

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "available", 2, 2,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "available", 2, 2,
    )

    assert (
        occurrences["W01"].completion.instant
        - occurrences["W01"].start.instant
    ).total_seconds() == 1800

    assert (
        occurrences["W02"].completion.instant
        - occurrences["W02"].start.instant
    ).total_seconds() == 600


def test_equal_timestamps_with_distinct_identity(helpers):

    ingestion = ingest(
        helpers,
        [
            inline(
                event_id="E001",
                activity_instance_id="W01",
            ),
            inline(
                event_id="E002",
                activity_instance_id="W02",
            ),
        ],
    )

    result = assess(ingestion)

    assert len(result.temporal_assessment.occurrences) == 2

    assert_evidence(
        result,
        Capability.FREQUENCY_DFG,
        "partial", 1, 1,
    )

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "available", 2, 2,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "available", 2, 2,
    )


def test_reused_instance_identity_is_ambiguous(helpers):

    ingestion = ingest(
        helpers,
        [
            transition(
                "start",
                START,
                event_id="E001",
            ),
            transition(
                "complete",
                COMPLETE,
                event_id="E002",
            ),
            transition(
                "start",
                "2026-10-01T10:00:00Z",
                event_id="E003",
            ),
            transition(
                "complete",
                "2026-10-01T10:15:00Z",
                event_id="E004",
            ),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    occurrence, = result.temporal_assessment.occurrences

    assert occurrence.source_event_indices == (0, 1, 2, 3)

    assert "DUPLICATE_PRIMARY_START" in (
        occurrence.association_ambiguities
    )

    assert "DUPLICATE_PRIMARY_COMPLETION" in (
        occurrence.association_ambiguities
    )

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "unavailable", 0, None,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "unavailable", 0, None,
    )


def test_missing_identity_limits_only_affected_scope(helpers):

    ingestion = ingest(
        helpers,
        [
            inline(activity_instance_id="W01"),
            inline(timestamp="2026-10-01T09:30:00Z"),
            inline(
                case_id="P002",
                activity_instance_id="W01",
            ),
        ],
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    occurrences = result.temporal_assessment.occurrences

    assert len(occurrences) == 3

    assert all(
        item.association_ambiguities
        for item in occurrences[:2]
    )

    assert not occurrences[2].association_ambiguities

    assert occurrences[2].case_id == "P002"

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "partial", 1, None,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "partial", 1, None,
    )


@pytest.mark.parametrize(
    ("field", "processing_status", "waiting_status"),
    [
        ("start_timestamp", "unavailable", "unavailable"),
        ("queue_entry", "available", "unavailable"),
    ],
)
def test_invalid_optional_time_is_not_imputed(
    helpers,
    field,
    processing_status,
    waiting_status,
):

    ingestion = ingest(
        helpers,
        [
            inline(**{
                field: "not-a-timestamp",
            }),
        ],
    )

    event, = ingestion.canonical_log.events

    assert getattr(event, field) is None

    assert any(
        issue.location == ("records", 0, field)
        for issue in ingestion.diagnostics.warnings
    )

    result = assess(ingestion)

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        processing_status,
        int(processing_status == "available"),
        1,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        waiting_status,
        int(waiting_status == "available"),
        1,
    )


def test_unmapped_lifecycle_prevents_unsupported_pairing(
    helpers,
):

    ingestion = ingest(
        helpers,
        [
            transition("queue_entry", QUEUE),
            transition("start", START),
            transition(
                "pause",
                "2026-10-01T09:05:00Z",
            ),
            transition("complete", COMPLETE),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    assert any(
        item.lifecycle == "unknown"
        for item in ingestion.canonical_log.events
    )

    result = assess(ingestion)

    occurrence, = result.temporal_assessment.occurrences

    assert "UNRESOLVED_LIFECYCLE_TRANSITION" in (
        occurrence.association_ambiguities
    )

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "unavailable", 0, None,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "unavailable", 0, None,
    )


@pytest.mark.parametrize(
    "different_scope",
    [
        {"case_id": "P002"},
        {"activity": "Inspection"},
    ],
)
def test_instance_id_does_not_override_scope(
    helpers,
    different_scope,
):

    ingestion = ingest(
        helpers,
        [
            transition("start", START),
            transition(
                "complete",
                COMPLETE,
                **different_scope,
            ),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    assert len(result.temporal_assessment.occurrences) == 2

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "unavailable", 0, 2,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "unavailable", 0, 2,
    )


# =========================================================
# DIAGNOSTIC PROBES
#
# These tests assert their setup conditions only.
# Their printed observations must be reviewed separately.
# =========================================================


@pytest.mark.parametrize(
    "identified_first",
    [True, False],
)
def test_mixed_event_identity_is_detected(
    helpers,
    identified_first,
):

    rows = [
        inline(event_id="E001"),
        inline(),
    ]

    if not identified_first:

        rows.reverse()

    ingestion = ingest(helpers, rows)

    result = assess(ingestion)

    assert len(ingestion.canonical_log.events) == 2

    assert sum(
        item.event_id is not None
        for item in ingestion.canonical_log.events
    ) == 1

    duplicate_warnings = tuple(
        issue
        for issue in ingestion.diagnostics.warnings
        if issue.code == "POTENTIAL_DUPLICATE_OBSERVATION"
    )

    warning, = duplicate_warnings

    expected_anchor = (
        1 if identified_first else 0
    )

    assert warning.location == (
        "records", expected_anchor
    )

    assert len(result.temporal_assessment.occurrences) == 2

    assert all(
        "POTENTIAL_DUPLICATE_ASSOCIATION"
        in occurrence.association_ambiguities
        for occurrence in result.temporal_assessment.occurrences
    )

    assert all(
        occurrence.processing_status == "ambiguous"
        and occurrence.waiting_status == "ambiguous"
        for occurrence in result.temporal_assessment.occurrences
    )

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "unavailable", 0, None,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "unavailable", 0, None,
    )

    assert_evidence(
        result,
        Capability.FREQUENCY_DFG,
        "partial", 1, 1,
    )

    assert any(
        "Potential duplicate observations" in limitation
        for limitation in entry(
            result,
            Capability.FREQUENCY_DFG,
        ).limitations
    )

    assert result.quality_report.counts.excluded_event_count == 0

    assert result.quality_report.counts.normalized_event_count == 2


def test_invalid_redundant_endpoint_limits_capabilities(helpers):

    ingestion = ingest(
        helpers,
        [
            transition("queue_entry", QUEUE),
            transition("start", START),
            transition(
                "complete",
                COMPLETE,
                start_timestamp="not-a-timestamp",
            ),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    assert any(
        issue.location == (
            "records", 2, "start_timestamp"
        )
        for issue in ingestion.diagnostics.warnings
    )

    result = assess(ingestion)

    occurrence, = result.temporal_assessment.occurrences

    assert occurrence.processing_status == "eligible"

    assert occurrence.waiting_status == "eligible"

    assert occurrence.start.status == "resolved"

    for capability in (
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ):

        assert_evidence(
            result,
            capability,
            "partial", 1, 1,
        )

        assessment = entry(result, capability)

        assert assessment.coverage.coverage_ratio == 1.0

        assert any(
            "invalid redundant endpoint evidence" in limitation
            for limitation in assessment.limitations
        )

    limitation, = (
        result.temporal_assessment.redundant_endpoint_limitations
    )

    assert limitation.source_event_index == 2

    assert limitation.field.value == "start_timestamp"

    assert limitation.diagnostic_code == "TIMESTAMP_INVALID_FORMAT"

    assert limitation.occurrence_anchor == 0

    assert limitation.capabilities == (
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    )

    assert result.quality_report.ingestion_diagnostics == (
        ingestion.diagnostics
    )


def test_duplicate_limitations_do_not_depend_on_diagnostics(helpers):

    ingestion = ingest(
        helpers,
        [
            inline(),
            inline(),
        ],
    )

    assert "POTENTIAL_DUPLICATE_OBSERVATION" in codes(
        ingestion.diagnostics
    )

    original = assess(ingestion)

    modified = ingestion.model_copy(
        update={
            "diagnostics": ValidationResult(),
        }
    )

    modified.mapping_context.assert_matches_log(
        modified.canonical_log
    )

    changed = assess(modified)

    assert changed.quality_report.ingestion_diagnostics.issues == ()

    assert original.capability_report == changed.capability_report

    assert original.temporal_assessment == changed.temporal_assessment

    assert any(
        "Potential duplicate observations" in limitation
        for limitation in entry(
            changed,
            Capability.FREQUENCY_DFG,
        ).limitations
    )

    assert original.quality_report.assessment_diagnostics == (
        changed.quality_report.assessment_diagnostics
    )


def test_probe_modified_correlation_context(helpers):

    ingestion = ingest(
        helpers,
        [
            transition("queue_entry", QUEUE),
            transition("start", START),
            transition("complete", COMPLETE),
        ],
        semantics="lifecycle",
    )

    assert ingestion.mapping_context.correlation_rule is None

    original = assess(ingestion)

    assert_evidence(
        original,
        Capability.PROCESSING_DURATION,
        "unavailable", 0, None,
    )

    # Deliberately construct an untrusted internal object.
    # This is not a request through a public API.

    changed_context = ingestion.mapping_context.model_copy(
        update={
            "correlation_rule": RULE,
        }
    )

    modified = ingestion.model_copy(
        update={
            "mapping_context": changed_context,
        }
    )

    changed_context.assert_matches_log(
        modified.canonical_log
    )

    changed = assess(modified)

    emit_probe(
        "MODIFIED_CORRELATION_CONTEXT",
        original=snapshot(original),
        modified=snapshot(changed),
        same_revision_fingerprint=(
            changed_context.revision_fingerprint
            == ingestion.mapping_context.revision_fingerprint
        ),
        same_canonical_log_sha256=(
            changed_context.canonical_log_sha256
            == ingestion.mapping_context.canonical_log_sha256
        ),
    )


def test_equivalent_observations_with_distinct_event_ids(
    helpers,
):

    ingestion = ingest(
        helpers,
        [
            inline(event_id="E001"),
            inline(event_id="E002"),
        ],
    )

    result = assess(ingestion)

    assert "POTENTIAL_DUPLICATE_OBSERVATION" not in codes(
        ingestion.diagnostics
    )

    assert len(result.temporal_assessment.occurrences) == 2

    assert all(
        not occurrence.association_ambiguities
        for occurrence in result.temporal_assessment.occurrences
    )

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "available", 2, 2,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "available", 2, 2,
    )

    assert_evidence(
        result,
        Capability.FREQUENCY_DFG,
        "partial", 1, 1,
    )

    assert not any(
        "Potential duplicate observations" in limitation
        for limitation in entry(
            result,
            Capability.FREQUENCY_DFG,
        ).limitations
    )


def test_mixed_duplicates_preserve_independent_valid_occurrence(
    helpers,
):

    ingestion = ingest(
        helpers,
        [
            inline(
                event_id="E001",
                activity_instance_id="W01",
            ),
            inline(
                activity_instance_id="W01",
            ),
            inline(
                event_id="E002",
                activity_instance_id="W02",
            ),
        ],
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    occurrences = {
        occurrence.activity_instance_id: occurrence
        for occurrence in result.temporal_assessment.occurrences
    }

    assert set(occurrences) == {"W01", "W02"}

    assert occurrences["W01"].source_event_indices == (0, 1)

    assert occurrences["W02"].source_event_indices == (2,)

    assert "POTENTIAL_DUPLICATE_ASSOCIATION" in (
        occurrences["W01"].association_ambiguities
    )

    assert not occurrences["W02"].association_ambiguities

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "partial", 1, None,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "partial", 1, None,
    )

    assert result.temporal_assessment.eligible_processing_occurrences == (
        occurrences["W02"],
    )

    assert result.temporal_assessment.eligible_waiting_occurrences == (
        occurrences["W02"],
    )

    assert result.quality_report.counts.normalized_event_count == 3

    assert result.quality_report.counts.excluded_event_count == 0


def test_invalid_redundant_queue_limits_only_waiting(
    helpers,
):

    ingestion = ingest(
        helpers,
        [
            transition("queue_entry", QUEUE),
            transition("start", START),
            transition(
                "complete",
                COMPLETE,
                queue_entry="not-a-timestamp",
            ),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "available", 1, 1,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "partial", 1, 1,
    )

    limitation, = (
        result.temporal_assessment.redundant_endpoint_limitations
    )

    assert limitation.field.value == "queue_entry"

    assert limitation.source_event_index == 2

    assert limitation.capabilities == (
        Capability.QUEUE_WAITING_TIME,
    )

    assert entry(
        result,
        Capability.QUEUE_WAITING_TIME,
    ).coverage.coverage_ratio == 1.0


@pytest.mark.parametrize(
    "field",
    ["start_timestamp", "queue_entry"],
)
def test_missing_redundant_endpoint_does_not_limit(
    helpers,
    field,
):

    ingestion = ingest(
        helpers,
        [
            transition("queue_entry", QUEUE),
            transition("start", START),
            transition(
                "complete",
                COMPLETE,
                **{field: ""},
            ),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    assert any(
        issue.code == "SOURCE_VALUE_MISSING"
        and issue.location == ("records", 2, field)
        for issue in ingestion.diagnostics.warnings
    )

    result = assess(ingestion)

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "available", 1, 1,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "available", 1, 1,
    )

    assert (
        result.temporal_assessment.redundant_endpoint_limitations
        == ()
    )


def test_multiple_invalid_fields_count_one_affected_occurrence(
    helpers,
):

    ingestion = ingest(
        helpers,
        [
            transition(
                "queue_entry",
                QUEUE,
                start_timestamp="invalid-start",
            ),
            transition(
                "start",
                START,
                queue_entry="invalid-queue",
            ),
            transition(
                "complete",
                COMPLETE,
                start_timestamp="another-invalid-start",
            ),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    limitations = (
        result.temporal_assessment.redundant_endpoint_limitations
    )

    assert len(limitations) == 3

    assert tuple(
        item.source_event_index
        for item in limitations
    ) == (0, 1, 2)

    assert all(
        item.occurrence_anchor == 0
        for item in limitations
    )

    for capability in (
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ):

        assert_evidence(
            result,
            capability,
            "partial", 1, 1,
        )

        messages = entry(
            result,
            capability,
        ).limitations

        assert any(
            item.startswith("1 admissible intervals")
            for item in messages
        )

    assert result == assess(ingestion)


def test_invalid_redundant_value_does_not_resolve_conflict(
    helpers,
):

    ingestion = ingest(
        helpers,
        [
            transition(
                "queue_entry",
                QUEUE,
                start_timestamp="2026-10-01T08:55:00Z",
            ),
            transition("start", START),
            transition(
                "complete",
                COMPLETE,
                start_timestamp="invalid-start",
            ),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    occurrence, = result.temporal_assessment.occurrences

    assert occurrence.start.status == "ambiguous"

    assert occurrence.processing_status == "ambiguous"

    assert occurrence.waiting_status == "ambiguous"

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "unavailable", 0, 1,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "unavailable", 0, 1,
    )

    assert (
        result.temporal_assessment.redundant_endpoint_limitations
        == ()
    )

    assert any(
        issue.code == "TIMESTAMP_INVALID_FORMAT"
        for issue in result.quality_report.ingestion_diagnostics.issues
    )


def test_redundant_limitations_preserve_partial_population(
    helpers,
):

    ingestion = ingest(
        helpers,
        [
            transition("queue_entry", QUEUE, "W01"),
            transition("start", START, "W01"),
            transition(
                "complete",
                COMPLETE,
                "W01",
                start_timestamp="invalid-start",
            ),
            transition(
                "complete",
                COMPLETE,
                "W02",
            ),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    assert len(result.temporal_assessment.occurrences) == 2

    for capability in (
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ):

        assert_evidence(
            result,
            capability,
            "partial", 1, 2,
        )

        assessment = entry(result, capability)

        assert assessment.coverage.coverage_ratio == 0.5

        assert any(
            "missing interval evidence" in limitation
            for limitation in assessment.limitations
        )

        assert any(
            "invalid redundant endpoint evidence" in limitation
            for limitation in assessment.limitations
        )

    limitation, = (
        result.temporal_assessment.redundant_endpoint_limitations
    )

    assert limitation.occurrence_anchor == 0


def test_redundant_start_with_only_waiting_eligible(
    helpers,
):

    ingestion = ingest(
        helpers,
        [
            transition(
                "queue_entry",
                QUEUE,
                start_timestamp="invalid-start",
            ),
            transition("start", START),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        "unavailable", 0, 1,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        "partial", 1, 1,
    )

    limitation, = (
        result.temporal_assessment.redundant_endpoint_limitations
    )

    assert limitation.field.value == "start_timestamp"

    assert limitation.capabilities == (
        Capability.QUEUE_WAITING_TIME,
    )

    occurrence, = result.temporal_assessment.occurrences

    assert occurrence.completion.status == "missing"

    assert occurrence.waiting_status == "eligible"


@pytest.mark.parametrize(
    "diagnostic_index",
    [0, 999],
)
def test_inconsistent_endpoint_diagnostic_is_not_used(
    helpers,
    diagnostic_index,
):

    from core.models.validation import ValidationIssue

    ingestion = ingest(
        helpers,
        [inline()],
    )

    original = assess(ingestion)

    warning = ValidationIssue(
        code="TIMESTAMP_INVALID_FORMAT",
        message="Synthetic inconsistent diagnostic.",
        severity="warning",
        location=(
            "records",
            diagnostic_index,
            "start_timestamp",
        ),
    )

    # Deliberately construct inconsistent internal diagnostic
    # evidence to exercise the defensive assessment branch.
    # This is not an authenticated or publicly accepted input.

    modified = ingestion.model_copy(
        update={
            "diagnostics": ValidationResult(
                issues=(
                    *ingestion.diagnostics.issues,
                    warning,
                ),
            ),
        }
    )

    result = assess(modified)

    assert result.temporal_assessment == (
        original.temporal_assessment
    )

    assert result.capability_report == (
        original.capability_report
    )

    assert (
        result.temporal_assessment.redundant_endpoint_limitations
        == ()
    )

    assert warning in (
        result.quality_report.ingestion_diagnostics.issues
    )


@pytest.mark.parametrize(
    "field",
    ["start_timestamp", "queue_entry"],
)
@pytest.mark.parametrize(
    "invalid_type",
    [True, False],
)
def test_xes_redundant_endpoint_quality(
    helpers,
    field,
    invalid_type,
):

    import xml.etree.ElementTree as ET

    root = ET.Element(
        "log",
        {"xmlns": "http://www.xes-standard.org/"},
    )

    trace = ET.SubElement(root, "trace")

    def attribute(parent, tag, key, value):

        ET.SubElement(
            parent,
            tag,
            {"key": key, "value": value},
        )

    attribute(
        trace, "string", "case_id", "P001"
    )

    valid_redundant_value = (
        START if field == "start_timestamp" else QUEUE
    )

    for index, (lifecycle, instant) in enumerate((
        ("queue_entry", QUEUE),
        ("start", START),
        ("complete", COMPLETE),
    )):

        event = ET.SubElement(trace, "event")

        attribute(
            event, "string", "activity", "Welding"
        )

        attribute(
            event, "date", "timestamp", instant
        )

        attribute(
            event, "string", "activity_instance_id", "W01"
        )

        attribute(
            event, "string", "lifecycle", lifecycle
        )

        if index == 0:

            attribute(
                event,
                "date",
                field,
                valid_redundant_value,
            )

        if index == 2 and invalid_type:

            attribute(
                event,
                "int",
                field,
                "123",
            )

    source = ET.tostring(
        root,
        encoding="utf-8",
        xml_declaration=True,
    )

    mapping = helpers["make_mapping"](
        source,
        source_format="xes",
        semantics="lifecycle",
    )

    payload = mapping.to_contract_dict()

    payload["field_mapping"] = {
        name: {
            "scope": (
                "xes_trace_attribute"
                if name == "case_id"
                else "xes_event_attribute"
            ),
            "name": name,
        }
        for name in (
            "case_id",
            "activity",
            "timestamp",
            "activity_instance_id",
            "lifecycle",
            field,
        )
    }

    payload["transformations"]["correlation_rule"] = RULE

    payload["transformations"]["lifecycle_mapping"] = (
        LIFECYCLE_MAPPING
    )

    mapping = EventLogMapping.model_validate(payload)

    service = helpers["make_service"](mapping)

    ingestion = service.ingest(
        source,
        mapping,
        authorization_ref=helpers["AUTH_REF"],
        quality_report_ref=helpers["QUALITY_REF"],
    )

    assert ingestion.is_successful, (
        ingestion.diagnostics.model_dump_json()
    )

    assert len(ingestion.canonical_log.events) == 3

    event = next(
        item
        for item in ingestion.canonical_log.events
        if item.source_event_index == 2
    )

    assert getattr(event, field) is None

    expected_diagnostic = (
        "XES_ATTRIBUTE_TYPE_UNSUPPORTED"
        if invalid_type
        else "SOURCE_ATTRIBUTE_MISSING"
    )

    assert any(
        issue.code == expected_diagnostic
        and issue.location == ("records", 2, field)
        for issue in ingestion.diagnostics.warnings
    )

    result = assess(ingestion)

    occurrence, = result.temporal_assessment.occurrences

    assert occurrence.source_event_indices == (0, 1, 2)

    assert occurrence.processing_status == "eligible"

    assert occurrence.waiting_status == "eligible"

    assert (
        occurrence.completion.instant
        - occurrence.start.instant
    ).total_seconds() == 900

    assert (
        occurrence.start.instant
        - occurrence.queue_entry.instant
    ).total_seconds() == 600

    expected_processing = (
        "partial"
        if invalid_type and field == "start_timestamp"
        else "available"
    )

    expected_waiting = (
        "partial" if invalid_type else "available"
    )

    assert_evidence(
        result,
        Capability.PROCESSING_DURATION,
        expected_processing,
        1,
        1,
    )

    assert_evidence(
        result,
        Capability.QUEUE_WAITING_TIME,
        expected_waiting,
        1,
        1,
    )

    limitations = (
        result.temporal_assessment.redundant_endpoint_limitations
    )

    if invalid_type:

        limitation, = limitations

        assert limitation.source_event_index == 2

        assert limitation.occurrence_anchor == 0

        assert limitation.field.value == field

        assert limitation.diagnostic_code == (
            "XES_ATTRIBUTE_TYPE_UNSUPPORTED"
        )

        expected_capabilities = (
            (
                Capability.PROCESSING_DURATION,
                Capability.QUEUE_WAITING_TIME,
            )
            if field == "start_timestamp"
            else (Capability.QUEUE_WAITING_TIME,)
        )

        assert limitation.capabilities == (
            expected_capabilities
        )

    else:

        assert limitations == ()

    assert result.quality_report.ingestion_diagnostics == (
        ingestion.diagnostics
    )

    assert result.quality_report.counts.excluded_event_count == 0

    assert result == assess(ingestion)
