"""End-to-end acceptance of the P05 quality/capability pipeline.

Original M1 fixtures are consumed through the actual ingestion
service and integrated assessment service.

Approval and authorization providers remain controlled test
doubles. Numerical interval assertions are independent test
oracles, not production metric implementations.
"""

import hashlib
import json

from collections import defaultdict
from pathlib import Path
import runpy

import pytest

from pydantic import ValidationError

from core.models.capabilities import (
    Capability,
    ImplementationStatus,
)

from core.models.mapping import EventLogMapping

from core.services.quality_service import (
    assess_quality_and_capabilities,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples/event_logs"

REPORT_REF = "acceptance-capability-001"

TEMPORAL_FIELDS = (
    "activity_instance_id",
    "resource_id",
    "start_timestamp",
    "queue_entry",
)

LIFECYCLE_MAPPING = {
    "queue_entry": "queue_entry",
    "start": "start",
    "complete": "complete",
}

ADVANCED = (
    Capability.WAITING_TIME_DYNAMICS,
    Capability.QUEUE_LENGTH,
    Capability.RESOURCE_UTILIZATION,
    Capability.CAPACITY_BOTTLENECK_ASSESSMENT,
)


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests/integration/test_ingestion_acceptance.py"
        )
    )


def execute(
    helpers,
    filename,
    *,
    source_format="csv",
    optional_fields=(),
    semantics="completion",
    source_timezone=None,
    lifecycle_mapping=None,
    correlation_rule=None,
    resource_role=None,
    original_selectors=False,
):

    source = (EXAMPLES / filename).read_bytes()

    mapping = helpers["make_mapping"](
        source,
        source_format=source_format,
        optional_fields=optional_fields,
        semantics=semantics,
        source_timezone=source_timezone,
        lifecycle_mapping=lifecycle_mapping,
        original_selectors=original_selectors,
    )

    payload = mapping.to_contract_dict()

    if correlation_rule is not None:

        payload["transformations"][
            "correlation_rule"
        ] = correlation_rule

    if resource_role is not None:

        payload["transformations"][
            "resource_role"
        ] = resource_role

    mapping = EventLogMapping.model_validate(payload)

    service = helpers["make_service"](mapping)

    ingestion = service.ingest(
        source,
        mapping,
        authorization_ref=helpers["AUTH_REF"],
        quality_report_ref=helpers["QUALITY_REF"],
    )

    return source, ingestion


def assess_fixture(helpers, filename, **options):

    source, ingestion = execute(
        helpers,
        filename,
        **options,
    )

    assert ingestion.is_successful, (
        ingestion.diagnostics.model_dump_json()
    )

    assert ingestion.mapping_context is not None

    result = assess_quality_and_capabilities(
        ingestion,
        capability_report_ref=REPORT_REF,
    )

    assert_common_invariants(
        source,
        ingestion,
        result,
    )

    return ingestion, result


def entries(result):

    return {
        item.capability: item
        for item in result.capability_report.assessments
    }


def capability(
    result,
    name,
    status,
    eligible,
    denominator,
):

    entry = entries(result)[name]

    assert entry.evidence_status == status

    assert entry.coverage is not None

    assert entry.coverage.eligible_count == eligible

    assert entry.coverage.denominator == denominator

    expected_ratio = (
        eligible / denominator
        if denominator
        else None
    )

    assert entry.coverage.coverage_ratio == expected_ratio

    if status != "available":

        assert entry.limitations

    return entry


def processing(result, status, eligible, denominator):

    return capability(
        result,
        Capability.PROCESSING_DURATION,
        status,
        eligible,
        denominator,
    )


def waiting(result, status, eligible, denominator):

    return capability(
        result,
        Capability.QUEUE_WAITING_TIME,
        status,
        eligible,
        denominator,
    )


def all_codes(result):

    report = result.quality_report

    return {
        issue.code
        for issue in (
            *report.ingestion_diagnostics.issues,
            *report.assessment_diagnostics.issues,
        )
    }


def assert_common_invariants(
    source,
    ingestion,
    result,
):

    log = ingestion.canonical_log

    quality = result.quality_report

    report = result.capability_report

    temporal = result.temporal_assessment

    assert quality.provenance == report.provenance

    assert report.capability_report_ref == REPORT_REF

    assert quality.provenance.input_sha256.lower() == (
        hashlib.sha256(source).hexdigest()
    )

    assert result.mapping_context == (
        ingestion.mapping_context
    )

    result.mapping_context.assert_matches_log(log)

    assert quality.counts.input_event_count == (
        ingestion.source_event_count
    )

    assert quality.counts.normalized_event_count == (
        len(log.events)
    )

    assert quality.counts.excluded_event_count == 0

    assert quality.ingestion_diagnostics == (
        ingestion.diagnostics
    )

    assert quality.ingestion_diagnostics.is_valid

    assert quality.assessment_diagnostics.is_valid

    assert len(report.assessments) == 12

    assert set(entries(result)) == set(Capability)

    assert all(
        item.implementation_status
        == ImplementationStatus.NOT_IMPLEMENTED
        for item in report.assessments
    )

    assert all(
        not item.can_execute
        for item in report.assessments
    )

    for name in ADVANCED:

        entry = entries(result)[name]

        assert entry.evidence_status == "unavailable"

        assert entry.coverage is None

    # Every canonical observation must belong to exactly
    # one candidate occurrence group.

    actual_indices = [
        index
        for occurrence in temporal.occurrences
        for index in occurrence.source_event_indices
    ]

    expected_indices = [
        event.source_event_index
        for event in log.events
    ]

    assert sorted(actual_indices) == sorted(expected_indices)

    # Independently verify endpoint provenance.

    by_index = {
        event.source_event_index: event
        for event in log.events
    }

    for occurrence in temporal.occurrences:

        for endpoint in (
            occurrence.queue_entry,
            occurrence.start,
            occurrence.completion,
        ):

            for observed in endpoint.observations:

                source_event = by_index[
                    observed.source_event_index
                ]

                assert observed.timestamp == getattr(
                    source_event,
                    observed.field.value,
                )

                assert source_event.case_id == (
                    occurrence.case_id
                )

                assert source_event.activity == (
                    occurrence.activity
                )

    assert entries(result)[
        Capability.PROCESSING_DURATION
    ].coverage.eligible_count == len(
        temporal.eligible_processing_occurrences
    )

    assert entries(result)[
        Capability.QUEUE_WAITING_TIME
    ].coverage.eligible_count == len(
        temporal.eligible_waiting_occurrences
    )


def observed_gaps(log):

    """Independent event-level oracle, for tests only."""

    cases = defaultdict(list)

    for event in log.events:

        cases[event.case_id].append(event)

    result = []

    for case_id in sorted(cases):

        events = sorted(
            cases[case_id],
            key=lambda item: (
                item.timestamp,
                item.source_event_index,
            ),
        )

        result.extend(
            (
                second.timestamp - first.timestamp
            ).total_seconds()
            for first, second in zip(
                events,
                events[1:],
            )
        )

    return result


# ---------------------------------------------------------
# Original M1 successful ingestion cases
# ---------------------------------------------------------


def test_vc01_completion_only(helpers):

    ingestion, result = assess_fixture(
        helpers,
        "completion_only.csv",
    )

    assert len(ingestion.canonical_log.events) == 4

    assert result.quality_report.counts.case_count == 1

    capability(
        result,
        Capability.FREQUENCY_DFG,
        "available", 3, 3,
    )

    capability(
        result,
        Capability.INTER_EVENT_GAPS,
        "available", 3, 3,
    )

    capability(
        result,
        Capability.PROCESS_VARIANTS,
        "available", 1, 1,
    )

    processing(result, "unavailable", 0, 4)

    waiting(result, "unavailable", 0, 4)

    gaps = observed_gaps(ingestion.canonical_log)

    assert gaps == [1800, 2700, 900]

    events = ingestion.canonical_log.events

    assert (
        max(item.timestamp for item in events)
        - min(item.timestamp for item in events)
    ).total_seconds() == 5400


def test_vc02_enriched_occurrence(helpers):

    ingestion, result = assess_fixture(
        helpers,
        "complete_temporal_log.csv",
        optional_fields=TEMPORAL_FIELDS,
        resource_role="machine",
    )

    processing(result, "available", 1, 1)

    waiting(result, "available", 1, 1)

    occurrence, = result.temporal_assessment.occurrences

    assert (
        occurrence.completion.instant
        - occurrence.start.instant
    ).total_seconds() == 900

    assert (
        occurrence.start.instant
        - occurrence.queue_entry.instant
    ).total_seconds() == 600

    capability(
        result,
        Capability.RESOURCE_GROUPING,
        "available", 1, 1,
    )


def test_vc03_correlated_lifecycle(helpers):

    ingestion, result = assess_fixture(
        helpers,
        "paired_lifecycle.csv",
        optional_fields=(
            "activity_instance_id",
            "lifecycle",
        ),
        semantics="lifecycle",
        lifecycle_mapping=LIFECYCLE_MAPPING,
        correlation_rule="case_activity_instance",
    )

    assert len(ingestion.canonical_log.events) == 3

    occurrence, = result.temporal_assessment.occurrences

    assert occurrence.source_event_indices == (0, 1, 2)

    processing(result, "available", 1, 1)

    waiting(result, "available", 1, 1)

    assert (
        occurrence.completion.instant
        - occurrence.start.instant
    ).total_seconds() == 900

    assert (
        occurrence.start.instant
        - occurrence.queue_entry.instant
    ).total_seconds() == 600

    assert entries(result)[
        Capability.OBSERVED_REPETITIONS
    ].evidence_status == "partial"


def test_vc04_minimal_xes(helpers):

    ingestion, result = assess_fixture(
        helpers,
        "minimal_log.xes",
        source_format="xes",
    )

    assert len(ingestion.canonical_log.events) == 2

    assert observed_gaps(
        ingestion.canonical_log
    ) == [4500]

    capability(
        result,
        Capability.INTER_EVENT_GAPS,
        "available", 1, 1,
    )

    processing(result, "unavailable", 0, 2)

    waiting(result, "unavailable", 0, 2)


@pytest.mark.parametrize(
    "filename",
    [
        "validation/vc08_offsets.csv",
        "validation/vc11_ties.csv",
    ],
)
def test_vc08_vc11_ordering_ambiguity(
    helpers,
    filename,
):

    ingestion, result = assess_fixture(
        helpers,
        filename,
    )

    assert observed_gaps(
        ingestion.canonical_log
    ) == [0]

    assert "TIMESTAMP_ORDER_AMBIGUITY" in all_codes(result)

    for name in (
        Capability.FREQUENCY_DFG,
        Capability.INTER_EVENT_GAPS,
        Capability.PROCESS_VARIANTS,
    ):

        capability(
            result,
            name,
            "partial", 1, 1,
        )

    processing(result, "unavailable", 0, 2)

    waiting(result, "unavailable", 0, 2)


def test_vc09_queue_after_start(helpers):

    _, result = assess_fixture(
        helpers,
        "validation/vc09_queue_after_start.csv",
        optional_fields=TEMPORAL_FIELDS,
        resource_role="machine",
    )

    processing(result, "available", 1, 1)

    waiting(result, "unavailable", 0, 1)

    assert {
        "QUEUE_ENTRY_AFTER_START",
        "OCCURRENCE_QUEUE_ENTRY_AFTER_START",
    } <= all_codes(result)


def test_vc10_completion_before_start(helpers):

    _, result = assess_fixture(
        helpers,
        "validation/vc10_completion_before_start.csv",
        optional_fields=TEMPORAL_FIELDS,
        resource_role="machine",
    )

    processing(result, "unavailable", 0, 1)

    waiting(result, "available", 1, 1)

    assert {
        "COMPLETION_BEFORE_START",
        "OCCURRENCE_COMPLETION_BEFORE_START",
    } <= all_codes(result)

    occurrence, = result.temporal_assessment.occurrences

    assert occurrence.processing_status == "contradictory"

    assert occurrence.waiting_status == "eligible"


def test_vc12_potential_duplicates_preserved(helpers):

    ingestion, result = assess_fixture(
        helpers,
        "validation/vc12_potential_duplicates.csv",
    )

    assert len(ingestion.canonical_log.events) == 2

    assert len(result.temporal_assessment.occurrences) == 2

    assert "POTENTIAL_DUPLICATE_OBSERVATION" in all_codes(
        result
    )

    assert "OCCURRENCE_ASSOCIATION_AMBIGUITY" in all_codes(
        result
    )

    processing(result, "unavailable", 0, None)

    waiting(result, "unavailable", 0, None)

    capability(
        result,
        Capability.FREQUENCY_DFG,
        "partial", 1, 1,
    )


def test_vc13_ambiguous_lifecycle(helpers):

    _, result = assess_fixture(
        helpers,
        "validation/vc13_ambiguous_lifecycle.csv",
        optional_fields=("lifecycle",),
        semantics="lifecycle",
        lifecycle_mapping=LIFECYCLE_MAPPING,
    )

    assert len(result.temporal_assessment.occurrences) == 3

    processing(result, "unavailable", 0, None)

    waiting(result, "unavailable", 0, None)

    assert "OCCURRENCE_ASSOCIATION_AMBIGUITY" in all_codes(
        result
    )


def test_vc14_unknown_semantics(helpers):

    _, result = assess_fixture(
        helpers,
        "validation/vc14_unknown.csv",
        semantics="unknown",
    )

    capability(
        result,
        Capability.INTER_EVENT_GAPS,
        "available", 1, 1,
    )

    processing(result, "unavailable", 0, None)

    waiting(result, "unavailable", 0, None)

    assert all(
        item.completion.status == "missing"
        for item in result.temporal_assessment.occurrences
    )


def test_vc15_partial_waiting(helpers):

    _, result = assess_fixture(
        helpers,
        "validation/vc15_partial_wait.csv",
        optional_fields=TEMPORAL_FIELDS,
        resource_role="machine",
    )

    processing(result, "available", 2, 2)

    entry = waiting(result, "partial", 1, 2)

    assert entry.coverage.coverage_ratio == 0.5

    assert len(
        result.temporal_assessment.eligible_waiting_occurrences
    ) == 1


def test_vc17_identifier_preservation(helpers):

    ingestion, result = assess_fixture(
        helpers,
        "mapping_source.csv",
        original_selectors=True,
    )

    event, = ingestion.canonical_log.events

    assert event.case_id == "0007"

    occurrence, = result.temporal_assessment.occurrences

    assert occurrence.case_id == "0007"

    capability(
        result,
        Capability.INTER_EVENT_GAPS,
        "unavailable", 0, 0,
    )

    processing(result, "unavailable", 0, 1)

    waiting(result, "unavailable", 0, 1)


def test_vc19_zero_wait(helpers):

    _, result = assess_fixture(
        helpers,
        "validation/vc19_zero_wait.csv",
        optional_fields=TEMPORAL_FIELDS,
        resource_role="machine",
    )

    processing(result, "available", 1, 1)

    waiting(result, "available", 1, 1)

    occurrence, = (
        result.temporal_assessment.eligible_waiting_occurrences
    )

    assert (
        occurrence.start.instant
        - occurrence.queue_entry.instant
    ).total_seconds() == 0


def test_vc20_case_boundaries(helpers):

    ingestion, result = assess_fixture(
        helpers,
        "validation/vc20_case_boundaries.csv",
    )

    assert observed_gaps(
        ingestion.canonical_log
    ) == [3600, 4440]

    capability(
        result,
        Capability.FREQUENCY_DFG,
        "available", 2, 2,
    )

    capability(
        result,
        Capability.INTER_EVENT_GAPS,
        "available", 2, 2,
    )

    assert result.quality_report.counts.case_count == 2

    processing(result, "unavailable", 0, 4)

    waiting(result, "unavailable", 0, 4)


# ---------------------------------------------------------
# Original M1 rejected source cases
# ---------------------------------------------------------


def assert_rejected_before_assessment(ingestion):

    assert not ingestion.is_successful

    assert ingestion.canonical_log is None

    assert ingestion.mapping_context is None

    assert ingestion.diagnostics.errors

    with pytest.raises(
        ValueError,
        match="successful ingestion",
    ):

        assess_quality_and_capabilities(
            ingestion,
            capability_report_ref=REPORT_REF,
        )


@pytest.mark.parametrize(
    ("filename", "timezone", "optional_fields"),
    [
        ("vc05_empty.csv", None, ()),
        ("vc05_missing_column.csv", None, ()),
        ("vc06_null_case.csv", None, ()),
        ("vc06_blank_activity.csv", None, ()),
        ("vc06_invalid_timestamp.csv", None, ()),
        ("vc07_naive.csv", None, ()),
        ("vc07_dst_ambiguous.csv", "Europe/Rome", ()),
        ("vc07_dst_nonexistent.csv", "Europe/Rome", ()),
        ("vc12_duplicate_event_id.csv", None, ("event_id",)),
    ],
)
def test_invalid_sources_never_reach_assessment(
    helpers,
    filename,
    timezone,
    optional_fields,
):

    _, ingestion = execute(
        helpers,
        f"validation/{filename}",
        source_timezone=timezone,
        optional_fields=optional_fields,
    )

    assert_rejected_before_assessment(ingestion)


# ---------------------------------------------------------
# Confirmation and authorization boundaries
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [
        "proposed",
        "rejected",
        "changed_revision",
        "changed_source",
        "wrong_authorization",
    ],
)
def test_vc16_governance_boundary(helpers, failure):

    source = (
        EXAMPLES / "completion_only.csv"
    ).read_bytes()

    original = helpers["make_mapping"](source)

    service = helpers["make_service"](original)

    payload = original.to_contract_dict()

    authorization = helpers["AUTH_REF"]

    if failure in ("proposed", "rejected"):

        payload["approval"] = {"status": failure}

    elif failure == "changed_revision":

        payload["transformations"]["resource_role"] = (
            "machine"
        )

    elif failure == "changed_source":

        source += b"\n"

    elif failure == "wrong_authorization":

        authorization = "invalid-authorization"

    mapping = EventLogMapping.model_validate(payload)

    ingestion = service.ingest(
        source,
        mapping,
        authorization_ref=authorization,
        quality_report_ref=helpers["QUALITY_REF"],
    )

    assert_rejected_before_assessment(ingestion)


def test_vc18_unsupported_ocel_mapping():

    payload = json.loads(
        (
            EXAMPLES
            / "validation/vc18_unsupported_format.json"
        ).read_text(encoding="utf-8")
    )

    with pytest.raises(ValidationError):

        EventLogMapping.model_validate(payload)


# ---------------------------------------------------------
# Reproducibility and equivalent representations
# ---------------------------------------------------------


def test_inline_and_lifecycle_equivalence(helpers):

    _, inline = assess_fixture(
        helpers,
        "complete_temporal_log.csv",
        optional_fields=TEMPORAL_FIELDS,
        resource_role="machine",
    )

    _, lifecycle = assess_fixture(
        helpers,
        "paired_lifecycle.csv",
        optional_fields=(
            "activity_instance_id",
            "lifecycle",
        ),
        semantics="lifecycle",
        lifecycle_mapping=LIFECYCLE_MAPPING,
        correlation_rule="case_activity_instance",
    )

    first, = inline.temporal_assessment.occurrences

    second, = lifecycle.temporal_assessment.occurrences

    assert first.queue_entry.instant == second.queue_entry.instant

    assert first.start.instant == second.start.instant

    assert first.completion.instant == second.completion.instant

    assert first.waiting_status == second.waiting_status

    assert first.processing_status == second.processing_status

    assert first.source_event_indices != second.source_event_indices

    for name in (
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ):

        assert entries(inline)[name].coverage == (
            entries(lifecycle)[name].coverage
        )

    assert inline.quality_report.counts.normalized_event_count == 1

    assert lifecycle.quality_report.counts.normalized_event_count == 3


@pytest.mark.parametrize(
    ("filename", "source_format"),
    [
        ("completion_only.csv", "csv"),
        ("minimal_log.xes", "xes"),
    ],
)
def test_full_pipeline_reproducibility(
    helpers,
    filename,
    source_format,
):

    first_ingestion, first = assess_fixture(
        helpers,
        filename,
        source_format=source_format,
    )

    second_ingestion, second = assess_fixture(
        helpers,
        filename,
        source_format=source_format,
    )

    assert first_ingestion == second_ingestion

    assert first == second

    assert first.quality_report.model_dump_json() == (
        second.quality_report.model_dump_json()
    )

    assert first.capability_report.model_dump_json() == (
        second.capability_report.model_dump_json()
    )
