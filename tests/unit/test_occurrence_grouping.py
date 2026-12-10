"""Tests for deterministic candidate occurrence grouping."""

import json
from pathlib import Path

import pytest

from core.capabilities.occurrence_grouping import (
    group_occurrence_candidates,
)

from core.models.event_log import CanonicalEventLog
from core.models.mapping import EventLogMapping
from core.models.mapping_context import (
    build_verified_mapping_context,
)
from core.models.mapping_revision import snapshot_mapping
from core.models.validation import ValidationIssue, ValidationResult

from core.services.ingestion_service import (
    IngestionResult,
    IngestionStage,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples/event_logs"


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
    semantics="completion",
    correlation_rule=None,
    include_context=True,
):

    mapping_payload = json.loads(
        (
            EXAMPLES
            / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    mapping_payload["timestamp_semantics"] = semantics

    transformations = mapping_payload["transformations"]

    transformations.pop("correlation_rule", None)

    if correlation_rule is not None:

        transformations["correlation_rule"] = correlation_rule

    if semantics == "other_observed":

        transformations["timestamp_semantics_detail"] = (
            "Synthetic observation instant."
        )

    mapping = EventLogMapping.model_validate(
        mapping_payload
    )

    metadata = json.loads(
        (EXAMPLES / "canonical_log.json").read_text(
            encoding="utf-8"
        )
    )["metadata"]

    metadata["timestamp_semantics"] = semantics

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


def group(events, **options):

    return group_occurrence_candidates(
        make_ingestion(events, **options)
    )


def test_explicit_lifecycle_correlation():

    groups = group(
        [
            event(
                0,
                activity_instance_id="W01",
                lifecycle="queue_entry",
            ),
            event(
                1,
                activity_instance_id="W01",
                lifecycle="start",
            ),
            event(
                2,
                activity_instance_id="W01",
                lifecycle="complete",
            ),
        ],
        semantics="lifecycle",
        correlation_rule="case_activity_instance",
    )

    occurrence, = groups

    assert occurrence.case_id == "P001"
    assert occurrence.activity == "Welding"
    assert occurrence.activity_instance_id == "W01"
    assert occurrence.source_event_indices == (0, 1, 2)
    assert occurrence.association_ambiguities == ()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("case_id", "P002"),
        ("activity", "Inspection"),
        ("activity_instance_id", "W02"),
    ],
)
def test_explicit_identity_boundaries(field, value):

    first = event(
        0,
        activity_instance_id="W01",
    )

    second = event(
        1,
        activity_instance_id="W01",
    )

    second[field] = value

    groups = group(
        [first, second],
        correlation_rule="case_activity_instance",
    )

    assert len(groups) == 2

    assert [
        item.source_event_indices
        for item in groups
    ] == [(0,), (1,)]


def test_missing_identity_is_preserved():

    groups = group(
        [
            event(0, activity_instance_id="W01"),
            event(1),
        ],
        correlation_rule="case_activity_instance",
    )

    assert len(groups) == 2

    assert (
        groups[0].association_ambiguities
        == ("POSSIBLE_UNKEYED_OCCURRENCE_MEMBERS",)
    )

    assert (
        groups[1].association_ambiguities
        == ("MISSING_ACTIVITY_INSTANCE_ID",)
    )


def test_missing_identity_does_not_affect_other_scopes():

    groups = group(
        [
            event(0, activity_instance_id="W01"),
            event(1, case_id="P002"),
            event(2, activity="Inspection"),
        ],
        correlation_rule="case_activity_instance",
    )

    assert groups[0].association_ambiguities == ()

    assert all(
        "MISSING_ACTIVITY_INSTANCE_ID"
        in item.association_ambiguities
        for item in groups[1:]
    )


def test_no_implicit_lifecycle_correlation():

    groups = group(
        [
            event(
                0,
                activity_instance_id="W01",
                lifecycle="start",
            ),
            event(
                1,
                activity_instance_id="W01",
                lifecycle="complete",
            ),
        ],
        semantics="lifecycle",
    )

    assert len(groups) == 2

    assert all(
        "LIFECYCLE_CORRELATION_RULE_REQUIRED"
        in item.association_ambiguities
        for item in groups
    )


@pytest.mark.parametrize(
    "semantics",
    ["completion", "start"],
)
def test_inline_observations_are_individual_candidates(
    semantics,
):

    groups = group(
        [event(0), event(1)],
        semantics=semantics,
    )

    assert len(groups) == 2

    assert all(
        not item.association_ambiguities
        for item in groups
    )


def test_repeated_instance_id_without_rule():

    groups = group([
        event(0, activity_instance_id="W01"),
        event(1, activity_instance_id="W01"),
    ])

    assert len(groups) == 2

    assert all(
        "REPEATED_INSTANCE_ID_WITHOUT_RULE"
        in item.association_ambiguities
        for item in groups
    )


@pytest.mark.parametrize(
    ("semantics", "lifecycle"),
    [
        ("completion", "start"),
        ("completion", "unknown"),
        ("start", "complete"),
        ("start", "unknown"),
    ],
)
def test_conflicting_inline_semantics(
    semantics,
    lifecycle,
):

    occurrence, = group(
        [event(0, lifecycle=lifecycle)],
        semantics=semantics,
    )

    assert occurrence.association_ambiguities == (
        "INLINE_OBSERVATION_SEMANTICS_AMBIGUOUS",
    )


@pytest.mark.parametrize(
    "semantics",
    ["unknown", "other_observed"],
)
def test_unestablished_occurrence_semantics(semantics):

    occurrence, = group(
        [event(0)],
        semantics=semantics,
    )

    assert occurrence.association_ambiguities == (
        "OCCURRENCE_SEMANTICS_NOT_ESTABLISHED",
    )


@pytest.mark.parametrize(
    "rule",
    [None, "case_activity_instance"],
)
def test_potential_duplicates_are_preserved(rule):

    groups = group(
        [
            event(
                0,
                activity_instance_id="W01",
                timestamp="2026-10-01T08:00:00Z",
            ),
            event(
                1,
                activity_instance_id="W01",
                timestamp="2026-10-01T08:00:00Z",
            ),
        ],
        correlation_rule=rule,
    )

    assert sum(
        len(item.events)
        for item in groups
    ) == 2

    assert len(groups) == (1 if rule else 2)

    assert all(
        "POTENTIAL_DUPLICATE_ASSOCIATION"
        in item.association_ambiguities
        for item in groups
    )


def test_authoritative_event_ids_are_not_potential_duplicates():

    groups = group([
        event(
            0,
            event_id="E001",
            timestamp="2026-10-01T08:00:00Z",
        ),
        event(
            1,
            event_id="E002",
            timestamp="2026-10-01T08:00:00Z",
        ),
    ])

    assert len(groups) == 2

    assert all(
        "POTENTIAL_DUPLICATE_ASSOCIATION"
        not in item.association_ambiguities
        for item in groups
    )


def test_all_observations_are_partitioned_exactly_once():

    ingestion = make_ingestion(
        [
            event(4, activity_instance_id="W02"),
            event(1, activity_instance_id="W01"),
            event(3, activity_instance_id="W01"),
            event(0, activity_instance_id="W02"),
            event(2),
        ],
        correlation_rule="case_activity_instance",
    )

    before = ingestion.model_dump_json()

    first = group_occurrence_candidates(ingestion)

    second = group_occurrence_candidates(ingestion)

    assert first == second

    assert [
        item.source_event_indices
        for item in first
    ] == [
        (0, 4),
        (1, 3),
        (2,),
    ]

    indices = [
        index
        for item in first
        for index in item.source_event_indices
    ]

    assert sorted(indices) == [0, 1, 2, 3, 4]

    assert ingestion.model_dump_json() == before


def test_missing_mapping_context_is_rejected():

    ingestion = make_ingestion(
        [event(0)],
        include_context=False,
    )

    with pytest.raises(
        ValueError,
        match="verified mapping context",
    ):

        group_occurrence_candidates(ingestion)


def test_invalid_context_binding_is_rejected():

    ingestion = make_ingestion([event(0)])

    payload = ingestion.canonical_log.model_dump(
        mode="json"
    )

    payload["events"][0]["activity"] = "Modified"

    changed_log = CanonicalEventLog.model_validate(
        payload
    )

    # model_copy(update=...) deliberately bypasses
    # validation to exercise the assessment boundary.

    invalid_result = ingestion.model_copy(
        update={"canonical_log": changed_log}
    )

    with pytest.raises(
        ValueError,
        match="fingerprint does not match",
    ):

        group_occurrence_candidates(invalid_result)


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

        group_occurrence_candidates(ingestion)


@pytest.mark.parametrize(
    "invalid_input",
    [None, {}, "invalid"],
)
def test_invalid_grouping_input(invalid_input):

    with pytest.raises(TypeError):

        group_occurrence_candidates(invalid_input)
