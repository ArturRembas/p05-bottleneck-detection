"""Tests for conservative resource and advanced assessment."""

import json
from pathlib import Path

import pytest

from core.capabilities.resource import (
    assess_resource_and_advanced_capabilities,
)

from core.models.capabilities import (
    Capability,
    EvidenceUnit,
    ImplementationStatus,
)

from core.models.event_log import CanonicalEventLog
from core.models.mapping import EventLogMapping

from core.models.mapping_context import (
    build_verified_mapping_context,
)

from core.models.mapping_revision import snapshot_mapping

from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)

from core.services.ingestion_service import (
    IngestionResult,
    IngestionStage,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples/event_logs"

ADVANCED_CAPABILITIES = (
    Capability.WAITING_TIME_DYNAMICS,
    Capability.QUEUE_LENGTH,
    Capability.RESOURCE_UTILIZATION,
    Capability.CAPACITY_BOTTLENECK_ASSESSMENT,
)


def event(index, **overrides):

    data = {
        "case_id": "P001",
        "activity": "Welding",
        "timestamp": f"2026-10-01T08:{index:02d}:00Z",
        "source_event_index": index,
    }

    data.update(overrides)

    return data


def make_ingestion(
    events,
    *,
    resource_role=None,
    include_context=True,
):

    mapping_payload = json.loads(
        (
            EXAMPLES
            / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    mapping_payload["transformations"].pop(
        "resource_role",
        None,
    )

    if resource_role is not None:

        mapping_payload["transformations"][
            "resource_role"
        ] = resource_role

    if any(
        item.get("resource_id") is not None
        for item in events
    ):

        mapping_payload["field_mapping"]["resource_id"] = {
            "scope": "csv_column",
            "name": "Machine",
        }

    mapping = EventLogMapping.model_validate(
        mapping_payload
    )

    metadata = json.loads(
        (EXAMPLES / "canonical_log.json").read_text(
            encoding="utf-8"
        )
    )["metadata"]

    log = CanonicalEventLog.model_validate({
        "metadata": metadata,
        "events": events,
    })

    context = None

    if include_context:

        context = build_verified_mapping_context(
            snapshot_mapping(mapping),
            log,
        )

    return IngestionResult(
        stage=IngestionStage.COMPLETED,
        source_event_count=len(events),
        canonical_log=log,
        mapping_context=context,
        diagnostics=ValidationResult(),
    )


def assess(events, **options):

    ingestion = make_ingestion(
        events,
        **options,
    )

    return {
        item.capability: item
        for item in assess_resource_and_advanced_capabilities(
            ingestion
        )
    }


def assert_resource_coverage(
    entry,
    status,
    eligible,
    denominator,
    ratio,
):

    assert entry.evidence_status == status

    assert entry.coverage.unit == EvidenceUnit.EVENT

    assert entry.coverage.eligible_count == eligible

    assert entry.coverage.denominator == denominator

    assert entry.coverage.coverage_ratio == ratio


# ---------------------------------------------------------
# Resource grouping
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    ["machine", "operator", "station", "pool"],
)
def test_supported_resource_roles(role):

    result = assess(
        [
            event(0, resource_id="R01"),
            event(1, resource_id="R02"),
        ],
        resource_role=role,
    )

    assert_resource_coverage(
        result[Capability.RESOURCE_GROUPING],
        "available",
        2,
        2,
        1.0,
    )


def test_partial_resource_coverage():

    result = assess(
        [
            event(0, resource_id="M01"),
            event(1, resource_id="M02"),
            event(2, resource_id="M02"),
            event(3),
        ],
        resource_role="machine",
    )

    entry = result[Capability.RESOURCE_GROUPING]

    assert_resource_coverage(
        entry,
        "partial",
        3,
        4,
        0.75,
    )

    assert any(
        "no resource identifier" in item
        for item in entry.limitations
    )


def test_missing_resource_identifiers():

    result = assess(
        [event(0), event(1)],
        resource_role="machine",
    )

    assert_resource_coverage(
        result[Capability.RESOURCE_GROUPING],
        "unavailable",
        0,
        2,
        0.0,
    )


def test_resource_identifiers_without_declared_role():

    result = assess([
        event(0, resource_id="M01"),
        event(1, resource_id="M02"),
    ])

    entry = result[Capability.RESOURCE_GROUPING]

    assert_resource_coverage(
        entry,
        "unavailable",
        0,
        2,
        0.0,
    )

    assert any(
        "does not declare" in item
        for item in entry.limitations
    )


@pytest.mark.parametrize(
    "role",
    ["unknown", "other", "custom-resource-description"],
)
def test_unsupported_resource_role(role):

    result = assess(
        [event(0, resource_id="R01")],
        resource_role=role,
    )

    entry = result[Capability.RESOURCE_GROUPING]

    assert_resource_coverage(
        entry,
        "unavailable",
        0,
        1,
        0.0,
    )

    assert any(
        "not supported" in item
        for item in entry.limitations
    )


def test_resource_is_not_inferred_from_activity():

    result = assess(
        [
            event(0, activity="Machine-01"),
            event(1, activity="Machine-02"),
        ],
        resource_role="machine",
    )

    assert_resource_coverage(
        result[Capability.RESOURCE_GROUPING],
        "unavailable",
        0,
        2,
        0.0,
    )


def test_resource_coverage_counts_events_not_resources():

    result = assess(
        [
            event(0, resource_id="M01"),
            event(1, resource_id="M01"),
            event(2, resource_id="M01"),
        ],
        resource_role="machine",
    )

    assert_resource_coverage(
        result[Capability.RESOURCE_GROUPING],
        "available",
        3,
        3,
        1.0,
    )


# ---------------------------------------------------------
# Advanced capabilities
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "capability",
    ADVANCED_CAPABILITIES,
)
def test_complete_inline_evidence_does_not_establish_advanced_metrics(
    capability,
):

    result = assess(
        [
            event(
                0,
                resource_id="M01",
                queue_entry="2026-10-01T07:40:00Z",
                start_timestamp="2026-10-01T07:50:00Z",
            ),
            event(
                1,
                resource_id="M02",
                queue_entry="2026-10-01T07:30:00Z",
                start_timestamp="2026-10-01T07:55:00Z",
            ),
        ],
        resource_role="machine",
    )

    entry = result[capability]

    assert entry.evidence_status == "unavailable"

    assert entry.coverage is None

    assert entry.limitations

    assert not entry.can_execute


def test_observed_case_span_is_not_observation_window():

    result = assess(
        [
            event(0),
            event(
                1,
                timestamp="2026-10-31T08:00:00Z",
            ),
        ]
    )

    entry = result[Capability.WAITING_TIME_DYNAMICS]

    assert entry.evidence_status == "unavailable"

    assert any(
        "observation window" in item
        for item in entry.limitations
    )


def test_positive_waiting_is_not_capacity_evidence():

    result = assess(
        [
            event(
                0,
                resource_id="M01",
                queue_entry="2026-10-01T01:00:00Z",
                start_timestamp="2026-10-01T07:50:00Z",
            ),
        ],
        resource_role="machine",
    )

    entry = result[
        Capability.CAPACITY_BOTTLENECK_ASSESSMENT
    ]

    assert entry.evidence_status == "unavailable"

    assert entry.coverage is None


def test_complete_inventory_and_implementation_status():

    result = assess(
        [event(0, resource_id="M01")],
        resource_role="machine",
    )

    assert set(result) == {
        Capability.RESOURCE_GROUPING,
        *ADVANCED_CAPABILITIES,
    }

    assert all(
        item.implementation_status
        == ImplementationStatus.NOT_IMPLEMENTED
        for item in result.values()
    )

    assert all(
        not item.can_execute
        for item in result.values()
    )


# ---------------------------------------------------------
# Provenance and reproducibility
# ---------------------------------------------------------


def test_assessment_is_deterministic_and_non_mutating():

    ingestion = make_ingestion(
        [
            event(0, resource_id="M01"),
            event(1),
        ],
        resource_role="machine",
    )

    before = ingestion.model_dump_json()

    first = assess_resource_and_advanced_capabilities(
        ingestion
    )

    second = assess_resource_and_advanced_capabilities(
        ingestion
    )

    assert first == second

    assert tuple(
        item.model_dump_json()
        for item in first
    ) == tuple(
        item.model_dump_json()
        for item in second
    )

    assert ingestion.model_dump_json() == before


def test_missing_context_is_rejected():

    ingestion = make_ingestion(
        [event(0)],
        include_context=False,
    )

    with pytest.raises(
        ValueError,
        match="verified mapping context",
    ):

        assess_resource_and_advanced_capabilities(
            ingestion
        )


def test_changed_resource_invalidates_log_binding():

    ingestion = make_ingestion(
        [event(0, resource_id="M01")],
        resource_role="machine",
    )

    payload = ingestion.canonical_log.model_dump(
        mode="json"
    )

    payload["events"][0]["resource_id"] = "M02"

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

        assess_resource_and_advanced_capabilities(
            invalid
        )


def test_failed_ingestion_is_rejected():

    ingestion = IngestionResult(
        stage=IngestionStage.CONFIRMATION,
        diagnostics=ValidationResult(
            issues=(
                ValidationIssue(
                    code="SYNTHETIC_FAILURE",
                    message="Synthetic failure.",
                ),
            )
        ),
    )

    with pytest.raises(
        ValueError,
        match="successful ingestion",
    ):

        assess_resource_and_advanced_capabilities(
            ingestion
        )


@pytest.mark.parametrize(
    "invalid_input",
    [None, {}, "invalid"],
)
def test_invalid_input_is_rejected(invalid_input):

    with pytest.raises(TypeError):

        assess_resource_and_advanced_capabilities(
            invalid_input
        )
