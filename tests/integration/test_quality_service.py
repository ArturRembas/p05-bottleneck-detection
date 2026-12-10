"""Integration tests for the quality and capability service.

Synthetic ingestion results exercise the assessment pipeline.
Trusted ingestion and original validation fixtures are evaluated
separately in end-to-end acceptance tests.
"""

from dataclasses import FrozenInstanceError
from pathlib import Path
import runpy

import pytest

from pydantic import ValidationError

from core.capabilities import temporal as temporal_module

from core.models.capabilities import (
    Capability,
    CapabilityReport,
    ImplementationStatus,
)

from core.models.event_log import CanonicalEventLog

from core.models.quality import QualityReport

from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)

from core.services import quality_service as service_module

from core.services.ingestion_service import (
    IngestionResult,
    IngestionStage,
)

from core.services.quality_service import (
    assess_quality_and_capabilities,
)


ROOT = Path(__file__).resolve().parents[2]

REPORT_REF = "synthetic-capability-001"

RULE = "case_activity_instance"

QUEUE = "2026-10-01T07:40:00Z"

START = "2026-10-01T07:50:00Z"


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests/unit/test_occurrence_grouping.py"
        )
    )


@pytest.fixture(scope="module")
def resource_helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests/unit/test_resource_capabilities.py"
        )
    )


@pytest.fixture
def ingestion(helpers):

    event = helpers["event"]

    return helpers["make_ingestion"]([
        event(
            0,
            activity="Cutting",
            queue_entry=QUEUE,
            start_timestamp=START,
        ),
        event(
            1,
            activity="Welding",
            queue_entry=QUEUE,
            start_timestamp=START,
        ),
    ])


def assess(ingestion, **overrides):

    options = {
        "capability_report_ref": REPORT_REF,
    }

    options.update(overrides)

    return assess_quality_and_capabilities(
        ingestion,
        **options,
    )


def inventory(result):

    return {
        item.capability: item
        for item in result.capability_report.assessments
    }


# ---------------------------------------------------------
# Complete integrated report
# ---------------------------------------------------------


def test_complete_capability_inventory(ingestion):

    result = assess(ingestion)

    entries = result.capability_report.assessments

    assert len(entries) == 12

    assert len({
        item.capability
        for item in entries
    }) == 12

    assert set(inventory(result)) == set(Capability)

    assert all(
        item.implementation_status
        == ImplementationStatus.NOT_IMPLEMENTED
        for item in entries
    )

    assert all(
        not item.can_execute
        for item in entries
    )


def test_expected_capability_statuses(ingestion):

    entries = inventory(
        assess(ingestion)
    )

    expected = {
        Capability.FREQUENCY_DFG: "available",
        Capability.PROCESS_VARIANTS: "available",
        Capability.OBSERVED_REPETITIONS: "partial",
        Capability.INTER_EVENT_GAPS: "available",
        Capability.OBSERVED_CASE_SPAN: "available",
        Capability.PROCESSING_DURATION: "available",
        Capability.QUEUE_WAITING_TIME: "available",
        Capability.RESOURCE_GROUPING: "unavailable",
        Capability.WAITING_TIME_DYNAMICS: "unavailable",
        Capability.QUEUE_LENGTH: "unavailable",
        Capability.RESOURCE_UTILIZATION: "unavailable",
        Capability.CAPACITY_BOTTLENECK_ASSESSMENT: "unavailable",
    }

    assert {
        capability: entry.evidence_status.value
        for capability, entry in entries.items()
    } == expected


def test_shared_provenance(ingestion):

    result = assess(ingestion)

    quality = result.quality_report

    capability = result.capability_report

    metadata = ingestion.canonical_log.metadata

    assert quality.provenance == capability.provenance

    assert quality.provenance.input_sha256 == (
        metadata.input_sha256
    )

    assert quality.provenance.mapping_id == (
        metadata.mapping_id
    )

    assert quality.provenance.mapping_version == (
        metadata.mapping_version
    )

    assert quality.provenance.quality_report_ref == (
        metadata.quality_report_ref
    )

    assert capability.capability_report_ref == REPORT_REF

    assert result.mapping_context == (
        ingestion.mapping_context
    )

    result.mapping_context.assert_matches_log(
        ingestion.canonical_log
    )


def test_quality_counts_and_temporal_evidence(ingestion):

    result = assess(ingestion)

    counts = result.quality_report.counts

    assert counts.input_event_count == 2

    assert counts.normalized_event_count == 2

    assert counts.excluded_event_count == 0

    assert counts.case_count == 1

    assert counts.activity_count == 2

    temporal = result.temporal_assessment

    assert len(temporal.occurrences) == 2

    assert len(temporal.eligible_processing_occurrences) == 2

    assert len(temporal.eligible_waiting_occurrences) == 2

    entries = inventory(result)

    for item in temporal.assessments:

        assert entries[item.capability] == item


def test_resource_grouping_is_integrated(resource_helpers):

    event = resource_helpers["event"]

    ingestion = resource_helpers["make_ingestion"](
        [
            event(0, resource_id="M01"),
            event(1),
        ],
        resource_role="machine",
    )

    result = assess(ingestion)

    resource = inventory(result)[
        Capability.RESOURCE_GROUPING
    ]

    assert resource.evidence_status == "partial"

    assert resource.coverage.eligible_count == 1

    assert resource.coverage.denominator == 2

    assert resource.coverage.coverage_ratio == 0.5


# ---------------------------------------------------------
# Integrated quality diagnostics
# ---------------------------------------------------------


def test_ingestion_diagnostics_are_preserved(ingestion):

    warning = ValidationIssue(
        code="SYNTHETIC_INGESTION_WARNING",
        message="Synthetic warning.",
        severity="warning",
        location=("records", 0),
    )

    updated = IngestionResult.model_validate({
        **ingestion.model_dump(mode="python"),
        "diagnostics": ValidationResult(
            issues=(warning,)
        ),
    })

    result = assess(updated)

    assert result.quality_report.ingestion_diagnostics.issues == (
        warning,
    )

    assert result.quality_report.assessment_diagnostics.issues == ()


def test_inline_and_occurrence_diagnostics_are_retained(
    helpers,
):

    ingestion = helpers["make_ingestion"]([
        helpers["event"](
            0,
            queue_entry="2026-10-01T07:55:00Z",
            start_timestamp=START,
        ),
    ])

    result = assess(ingestion)

    diagnostics = (
        result.quality_report.assessment_diagnostics
    )

    assert tuple(
        issue.code
        for issue in diagnostics.issues
    ) == (
        "QUEUE_ENTRY_AFTER_START",
        "OCCURRENCE_QUEUE_ENTRY_AFTER_START",
    )

    assert diagnostics.is_valid

    assert result.quality_report.counts.excluded_event_count == 0

    entries = inventory(result)

    assert entries[
        Capability.QUEUE_WAITING_TIME
    ].evidence_status == "unavailable"

    assert entries[
        Capability.PROCESSING_DURATION
    ].evidence_status == "available"


def test_correlated_anomaly_is_added_to_quality_report(
    helpers,
):

    event = helpers["event"]

    ingestion = helpers["make_ingestion"](
        [
            event(
                0,
                activity_instance_id="W01",
                lifecycle="queue_entry",
                timestamp="2026-10-01T08:15:00Z",
            ),
            event(
                1,
                activity_instance_id="W01",
                lifecycle="start",
                timestamp="2026-10-01T08:10:00Z",
            ),
            event(
                2,
                activity_instance_id="W01",
                lifecycle="complete",
                timestamp="2026-10-01T08:25:00Z",
            ),
        ],
        semantics="lifecycle",
        correlation_rule=RULE,
    )

    result = assess(ingestion)

    issue, = (
        result.quality_report.assessment_diagnostics.issues
    )

    assert issue.code == (
        "OCCURRENCE_QUEUE_ENTRY_AFTER_START"
    )

    assert issue.location == (
        "records", 0, "occurrence", "queue_entry"
    )

    occurrence, = result.temporal_assessment.occurrences

    assert occurrence.waiting_status == "contradictory"

    assert occurrence.processing_status == "eligible"

    assert occurrence.source_event_indices == (0, 1, 2)

    assert result.quality_report.counts.normalized_event_count == 3


def test_ambiguous_occurrence_propagates_to_both_reports(
    helpers,
):

    ingestion = helpers["make_ingestion"](
        [
            helpers["event"](
                0,
                activity_instance_id="W01",
                lifecycle="start",
            ),
            helpers["event"](
                1,
                activity_instance_id="W01",
                lifecycle="complete",
            ),
        ],
        semantics="lifecycle",
    )

    result = assess(ingestion)

    assert len(
        result.quality_report.assessment_diagnostics.issues
    ) == 2

    assert all(
        issue.code == "OCCURRENCE_ASSOCIATION_AMBIGUITY"
        for issue in (
            result.quality_report.assessment_diagnostics.issues
        )
    )

    for capability in (
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ):

        entry = inventory(result)[capability]

        assert entry.evidence_status == "unavailable"

        assert entry.coverage.eligible_count == 0

        assert entry.coverage.denominator is None

    assert len(result.temporal_assessment.occurrences) == 2


# ---------------------------------------------------------
# Single occurrence resolution
# ---------------------------------------------------------


def test_occurrence_resolution_runs_exactly_once(
    ingestion,
    monkeypatch,
):

    calls = []

    original = temporal_module.resolve_occurrence_evidence

    def counted_resolution(value):

        calls.append(value)

        return original(value)

    monkeypatch.setattr(
        temporal_module,
        "resolve_occurrence_evidence",
        counted_resolution,
    )

    result = assess(ingestion)

    assert len(calls) == 1

    assert calls[0] is ingestion

    assert result.temporal_assessment.occurrences


def test_occurrence_quality_receives_same_resolved_evidence(
    ingestion,
    monkeypatch,
):

    received = []

    original = service_module.assess_occurrence_quality

    def capture_evidence(occurrences):

        received.append(occurrences)

        return original(occurrences)

    monkeypatch.setattr(
        service_module,
        "assess_occurrence_quality",
        capture_evidence,
    )

    result = assess(ingestion)

    assert len(received) == 1

    assert received[0] is (
        result.temporal_assessment.occurrences
    )


# ---------------------------------------------------------
# Boundaries and atomicity
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "invalid",
    [None, {}, "invalid"],
)
def test_invalid_input_is_rejected(invalid):

    with pytest.raises(TypeError):

        assess(invalid)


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
def test_failed_ingestion_is_rejected(stage):

    failed = IngestionResult(
        stage=stage,
        source_event_count=(
            2
            if stage == IngestionStage.NORMALIZATION
            else None
        ),
        diagnostics=ValidationResult(
            issues=(
                ValidationIssue(
                    code="SYNTHETIC_FAILURE",
                    message="Synthetic failure.",
                ),
            ),
        ),
    )

    with pytest.raises(
        ValueError,
        match="successful ingestion",
    ):

        assess(failed)


def test_missing_context_is_rejected(helpers):

    ingestion = helpers["make_ingestion"](
        [helpers["event"](0)],
        include_context=False,
    )

    with pytest.raises(
        ValueError,
        match="verified mapping context",
    ):

        assess(ingestion)


def test_modified_log_invalidates_assessment(ingestion):

    payload = ingestion.canonical_log.model_dump(
        mode="json"
    )

    payload["events"][0]["activity"] = "Modified"

    changed_log = CanonicalEventLog.model_validate(
        payload
    )

    invalid = ingestion.model_copy(
        update={"canonical_log": changed_log}
    )

    with pytest.raises(
        ValueError,
        match="fingerprint does not match",
    ):

        assess(invalid)


@pytest.mark.parametrize(
    "reference",
    [None, "", "   ", "\t", 123],
)
def test_invalid_report_reference_is_rejected(
    ingestion,
    reference,
    monkeypatch,
):

    def unexpected_assessment(*args, **kwargs):

        pytest.fail(
            "Assessment started with an invalid reference"
        )

    monkeypatch.setattr(
        service_module,
        "assess_temporal_capabilities",
        unexpected_assessment,
    )

    with pytest.raises(ValidationError):

        assess(
            ingestion,
            capability_report_ref=reference,
        )


@pytest.mark.parametrize(
    "component",
    [
        "assess_temporal_capabilities",
        "assess_structural_capabilities",
        "assess_resource_and_advanced_capabilities",
        "build_quality_report",
        "assess_occurrence_quality",
    ],
)
def test_component_failure_prevents_integrated_result(
    ingestion,
    component,
    monkeypatch,
):

    before = ingestion.model_dump_json()

    def fail(*args, **kwargs):

        raise RuntimeError("Synthetic component failure")

    monkeypatch.setattr(
        service_module,
        component,
        fail,
    )

    with pytest.raises(
        RuntimeError,
        match="Synthetic component failure",
    ):

        assess(ingestion)

    assert ingestion.model_dump_json() == before


def test_incomplete_inventory_is_rejected(
    ingestion,
    monkeypatch,
):

    monkeypatch.setattr(
        service_module,
        "assess_structural_capabilities",
        lambda value: (),
    )

    with pytest.raises(
        ValidationError,
        match="complete inventory",
    ):

        assess(ingestion)


def test_duplicate_capability_is_rejected(
    ingestion,
    monkeypatch,
):

    original = (
        service_module.assess_structural_capabilities
    )

    def duplicate(value):

        entries = original(value)

        return (*entries, entries[0])

    monkeypatch.setattr(
        service_module,
        "assess_structural_capabilities",
        duplicate,
    )

    with pytest.raises(
        ValidationError,
        match="Duplicate capability",
    ):

        assess(ingestion)


# ---------------------------------------------------------
# Reproducibility and immutability
# ---------------------------------------------------------


def test_integrated_assessment_is_deterministic(
    ingestion,
):

    before = ingestion.model_dump_json()

    first = assess(ingestion)

    second = assess(ingestion)

    assert first == second

    assert first.quality_report.model_dump_json() == (
        second.quality_report.model_dump_json()
    )

    assert first.capability_report.model_dump_json() == (
        second.capability_report.model_dump_json()
    )

    assert ingestion.model_dump_json() == before


def test_report_serialization_round_trip(ingestion):

    result = assess(ingestion)

    quality = QualityReport.model_validate_json(
        result.quality_report.model_dump_json()
    )

    capability = CapabilityReport.model_validate_json(
        result.capability_report.model_dump_json()
    )

    assert quality == result.quality_report

    assert capability == result.capability_report

    assert quality.provenance == capability.provenance


def test_integrated_result_is_immutable(ingestion):

    result = assess(ingestion)

    with pytest.raises(FrozenInstanceError):

        result.quality_report = None


def test_report_reference_does_not_change_evidence(
    ingestion,
):

    first = assess(ingestion)

    second = assess(
        ingestion,
        capability_report_ref="different-reference",
    )

    assert first.quality_report == second.quality_report

    assert first.temporal_assessment == (
        second.temporal_assessment
    )

    assert first.capability_report.assessments == (
        second.capability_report.assessments
    )

    assert first.capability_report.provenance == (
        second.capability_report.provenance
    )

    assert first.capability_report.capability_report_ref != (
        second.capability_report.capability_report_ref
    )
