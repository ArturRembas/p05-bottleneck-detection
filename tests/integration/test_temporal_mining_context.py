"""Verification of inherited temporal mining evidence."""

import csv
import io
import runpy

from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import pytest

from core.capabilities import temporal

from core.mining.context import prepare_mining_context

from core.mining.temporal_context import (
    prepare_temporal_mining_context,
)

from core.models.capabilities import (
    Capability,
    CapabilityReport,
)

from core.models.mapping import EventLogMapping

from core.services.quality_service import (
    assess_quality_and_capabilities,
)


HERE = Path(__file__).resolve().parent

DFG = runpy.run_path(
    str(HERE / "test_frequency_dfg.py")
)

QUEUE = "2026-10-01T08:00:00Z"

START = "2026-10-01T08:05:00Z"

COMPLETE = "2026-10-01T08:15:00Z"


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


def ingest(
    helpers,
    rows,
    *,
    optional_fields=(),
    semantics="completion",
    correlation_rule=None,
):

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

    lifecycle_mapping = (
        {
            "queue_entry": "queue_entry",
            "start": "start",
            "complete": "complete",
        }
        if semantics == "lifecycle"
        else None
    )

    mapping = helpers["make_mapping"](
        source,
        source_format="csv",
        optional_fields=optional_fields,
        semantics=semantics,
        lifecycle_mapping=lifecycle_mapping,
    )

    payload = mapping.to_contract_dict()

    if correlation_rule is not None:

        payload['transformations']['correlation_rule'] = correlation_rule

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

    return result


def prepare(ingestion):

    quality = assess_quality_and_capabilities(
        ingestion,
        capability_report_ref="synthetic-temporal-report",
    )

    context = prepare_mining_context(
        ingestion,
        quality.capability_report,
    )

    return context, quality


def inline_ingestion(helpers):

    return ingest(
        helpers,
        [
            (
                "0001", "Welding", COMPLETE,
                "W01", START, QUEUE,
            ),
            (
                "0002", "Inspection", COMPLETE,
                "I01", "", "",
            ),
        ],
        optional_fields=(
            "activity_instance_id",
            "start_timestamp",
            "queue_entry",
        ),
    )


def lifecycle_ingestion(
    helpers,
    *,
    correlated=True,
    invalid_redundant=False,
):

    return ingest(
        helpers,
        [
            (
                "0001", "Welding", QUEUE,
                "W01", "queue_entry", "",
            ),
            (
                "0001", "Welding", START,
                "W01", "start", "",
            ),
            (
                "0001", "Welding", COMPLETE,
                "W01", "complete",
                "invalid-timestamp"
                if invalid_redundant else "",
            ),
        ],
        optional_fields=(
            "activity_instance_id",
            "lifecycle",
            "start_timestamp",
        ),
        semantics="lifecycle",
        correlation_rule=(
            "case_activity_instance"
            if correlated else None
        ),
    )


@pytest.fixture
def ingestion(helpers):

    return inline_ingestion(helpers)


@pytest.fixture
def inputs(ingestion):

    return prepare(ingestion)


def replace_temporal(quality, **changes):

    return replace(
        quality,
        temporal_assessment=replace(
            quality.temporal_assessment,
            **changes,
        ),
    )


# =========================================================
# VERIFIED INHERITED TEMPORAL EVIDENCE
# =========================================================


def test_completion_only_profile(helpers):

    ingestion = DFG["ingest_rows"](
        helpers,
        DFG["REFERENCE_ROWS"],
    )

    context, quality = prepare(ingestion)

    prepared = prepare_temporal_mining_context(
        context, quality
    )

    assert prepared.candidate_occurrence_count == 6

    assert prepared.occurrence_denominator == 6

    assert prepared.eligible_processing_occurrences == ()

    assert prepared.eligible_waiting_occurrences == ()


def test_inline_occurrence_profile(inputs):

    context, quality = inputs

    prepared = prepare_temporal_mining_context(
        context, quality
    )

    assert prepared.candidate_occurrence_count == 2

    assert prepared.occurrence_denominator == 2

    processing, = (
        prepared.eligible_processing_occurrences
    )

    waiting, = (
        prepared.eligible_waiting_occurrences
    )

    assert processing == waiting

    assert processing.case_id == "0001"

    assert processing.activity == "Welding"

    assert processing.source_event_indices == (0,)

    assert (
        processing.completion.instant
        - processing.start.instant
    ).total_seconds() == 600

    assert (
        waiting.start.instant
        - waiting.queue_entry.instant
    ).total_seconds() == 300


def test_correlated_lifecycle_profile(helpers):

    context, quality = prepare(
        lifecycle_ingestion(helpers)
    )

    prepared = prepare_temporal_mining_context(
        context, quality
    )

    assert prepared.candidate_occurrence_count == 1

    assert prepared.occurrence_denominator == 1

    occurrence, = prepared.occurrences

    assert occurrence.source_event_indices == (0, 1, 2)

    assert prepared.eligible_processing_occurrences == (
        occurrence,
    )

    assert prepared.eligible_waiting_occurrences == (
        occurrence,
    )


def test_uncorrelated_lifecycle_has_unknown_denominator(
    helpers,
):

    context, quality = prepare(
        lifecycle_ingestion(
            helpers,
            correlated=False,
        )
    )

    prepared = prepare_temporal_mining_context(
        context, quality
    )

    assert prepared.candidate_occurrence_count == 3

    assert prepared.occurrence_denominator is None

    assert prepared.eligible_processing_occurrences == ()

    assert prepared.eligible_waiting_occurrences == ()


def test_redundant_endpoint_limitations_are_preserved(
    helpers,
):

    context, quality = prepare(
        lifecycle_ingestion(
            helpers,
            invalid_redundant=True,
        )
    )

    prepared = prepare_temporal_mining_context(
        context, quality
    )

    assert len(
        prepared.eligible_processing_occurrences
    ) == 1

    assert len(
        prepared.eligible_waiting_occurrences
    ) == 1

    limitation, = (
        prepared.temporal_assessment
        .redundant_endpoint_limitations
    )

    assert limitation.source_event_index == 2

    assert limitation.occurrence_anchor == 0

    assert limitation.field.value == "start_timestamp"

    assert set(limitation.capabilities) == {
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    }

    for capability in limitation.capabilities:

        assessment = context.assessment_for(capability)

        assert assessment.evidence_status == "partial"

        assert assessment.coverage.eligible_count == 1

        assert assessment.coverage.denominator == 1


# =========================================================
# CONTEXT REUSE AND IMPLEMENTATION PROJECTION
# =========================================================


def test_temporal_context_reuses_assessment(
    monkeypatch, inputs,
):

    context, quality = inputs

    def unexpected_call(*args, **kwargs):

        pytest.fail(
            "Temporal assessment was unexpectedly repeated"
        )

    monkeypatch.setattr(
        temporal,
        "resolve_occurrence_evidence",
        unexpected_call,
    )

    prepared = prepare_temporal_mining_context(
        context, quality
    )

    assert prepared.mining_context is context

    assert prepared.temporal_assessment is (
        quality.temporal_assessment
    )

    assert prepared.occurrences is (
        quality.temporal_assessment.occurrences
    )


def test_implementation_projection_is_accepted(
    ingestion, inputs,
):

    context, quality = inputs

    payload = context.capability_report.model_dump(
        mode="python"
    )

    payload["capability_report_ref"] = (
        "synthetic-temporal-execution-report"
    )

    for assessment in payload["assessments"]:

        if assessment["capability"] in (
            Capability.PROCESSING_DURATION,
            Capability.QUEUE_WAITING_TIME,
        ):

            assessment["implementation_status"] = (
                "implemented"
            )

    execution = CapabilityReport.model_validate(
        payload
    )

    execution_context = prepare_mining_context(
        ingestion,
        execution,
    )

    prepared = prepare_temporal_mining_context(
        execution_context,
        quality,
    )

    assert prepared.mining_context is execution_context

    assert prepared.temporal_assessment is (
        quality.temporal_assessment
    )

    assert all(
        item.implementation_status == "not_implemented"
        for item in quality.capability_report.assessments
    )


def test_temporal_context_is_immutable(inputs):

    prepared = prepare_temporal_mining_context(*inputs)

    with pytest.raises(FrozenInstanceError):

        prepared.temporal_assessment = None


# =========================================================
# INPUT AND REPORT INCONSISTENCIES
# =========================================================


def test_invalid_mining_context_rejected(inputs):

    _, quality = inputs

    with pytest.raises(TypeError):

        prepare_temporal_mining_context(None, quality)


def test_invalid_quality_result_rejected(inputs):

    context, _ = inputs

    with pytest.raises(TypeError):

        prepare_temporal_mining_context(context, None)


def test_invalid_temporal_result_rejected(inputs):

    context, quality = inputs

    changed = replace(
        quality,
        temporal_assessment=None,
    )

    with pytest.raises(
        TypeError,
        match="Expected a TemporalAssessmentResult",
    ):

        prepare_temporal_mining_context(
            context, changed
        )


def test_different_mapping_context_rejected(inputs):

    context, quality = inputs

    changed_mapping = (
        context.mapping_context.model_copy(
            update={
                "revision_fingerprint": "f" * 64,
            }
        )
    )

    changed = replace_temporal(
        quality,
        mapping_context=changed_mapping,
    )

    with pytest.raises(
        ValueError,
        match="Temporal mapping context differs",
    ):

        prepare_temporal_mining_context(
            context, changed
        )


def test_modified_execution_assessment_rejected(
    ingestion, inputs,
):

    context, quality = inputs

    payload = context.capability_report.model_dump(
        mode="python"
    )

    for assessment in payload["assessments"]:

        if assessment["capability"] == (
            Capability.PROCESSING_DURATION
        ):

            assessment["rationale"] = (
                "Different synthetic rationale."
            )

    report = CapabilityReport.model_validate(payload)

    changed_context = prepare_mining_context(
        ingestion, report
    )

    with pytest.raises(
        ValueError,
        match="changed evidence information",
    ):

        prepare_temporal_mining_context(
            changed_context, quality
        )


def test_incomplete_temporal_assessment_inventory(inputs):

    context, quality = inputs

    changed = replace_temporal(
        quality,
        assessments=(
            quality.temporal_assessment.assessments[:1]
        ),
    )

    with pytest.raises(
        ValueError,
        match="Invalid temporal assessment inventory",
    ):

        prepare_temporal_mining_context(
            context, changed
        )


def test_temporal_assessment_must_match_original_report(
    inputs,
):

    context, quality = inputs

    first, second = (
        quality.temporal_assessment.assessments
    )

    first = first.model_copy(
        update={
            "rationale": "Modified temporal rationale.",
        }
    )

    changed = replace_temporal(
        quality,
        assessments=(first, second),
    )

    with pytest.raises(
        ValueError,
        match="differs from original report",
    ):

        prepare_temporal_mining_context(
            context, changed
        )


# =========================================================
# OCCURRENCE AND ENDPOINT CONSISTENCY
# =========================================================


def test_missing_occurrence_rejected(inputs):

    context, quality = inputs

    changed = replace_temporal(
        quality,
        occurrences=(
            quality.temporal_assessment.occurrences[:1]
        ),
    )

    with pytest.raises(
        ValueError,
        match="does not partition canonical observations",
    ):

        prepare_temporal_mining_context(
            context, changed
        )


def test_reused_observation_rejected(inputs):

    context, quality = inputs

    occurrences = (
        quality.temporal_assessment.occurrences
    )

    changed = replace_temporal(
        quality,
        occurrences=(
            *occurrences,
            occurrences[0],
        ),
    )

    with pytest.raises(
        ValueError,
        match="belongs to multiple occurrences",
    ):

        prepare_temporal_mining_context(
            context, changed
        )


def test_unknown_source_observation_rejected(inputs):

    context, quality = inputs

    first, second = (
        quality.temporal_assessment.occurrences
    )

    second = second.model_copy(
        update={
            "source_event_indices": (999,),
        }
    )

    changed = replace_temporal(
        quality,
        occurrences=(first, second),
    )

    with pytest.raises(
        ValueError,
        match="references an unknown observation",
    ):

        prepare_temporal_mining_context(
            context, changed
        )


@pytest.mark.parametrize(
    "change",
    [
        {"case_id": "different-case"},
        {"activity": "different-activity"},
    ],
)
def test_occurrence_identity_must_match_canonical_log(
    inputs, change,
):

    context, quality = inputs

    first, second = (
        quality.temporal_assessment.occurrences
    )

    first = first.model_copy(update=change)

    changed = replace_temporal(
        quality,
        occurrences=(first, second),
    )

    with pytest.raises(
        ValueError,
        match="identity differs from canonical observation",
    ):

        prepare_temporal_mining_context(
            context, changed
        )


def test_endpoint_timestamp_must_match_canonical_log(
    inputs,
):

    from datetime import timedelta

    context, quality = inputs

    first, second = (
        quality.temporal_assessment.occurrences
    )

    observation, = first.start.observations

    modified_observation = observation.model_copy(
        update={
            "timestamp": (
                observation.timestamp
                + timedelta(seconds=1)
            ),
        }
    )

    modified_endpoint = first.start.model_copy(
        update={
            "observations": (modified_observation,),
        }
    )

    first = first.model_copy(
        update={"start": modified_endpoint}
    )

    changed = replace_temporal(
        quality,
        occurrences=(first, second),
    )

    with pytest.raises(
        ValueError,
        match="Endpoint evidence differs",
    ):

        prepare_temporal_mining_context(
            context, changed
        )


def test_eligible_population_cannot_be_modified(inputs):

    from core.models.occurrence import EndpointEvidence

    context, quality = inputs

    first, second = (
        quality.temporal_assessment.occurrences
    )

    first = first.model_copy(
        update={
            "completion": EndpointEvidence(
                status="missing",
                observations=(),
            ),
        }
    )

    changed = replace_temporal(
        quality,
        occurrences=(first, second),
    )

    with pytest.raises(
        ValueError,
        match="coverage differs from eligible intervals",
    ):

        prepare_temporal_mining_context(
            context, changed
        )


def test_redundant_limitation_requires_valid_reference(
    helpers,
):

    context, quality = prepare(
        lifecycle_ingestion(
            helpers,
            invalid_redundant=True,
        )
    )

    limitation, = (
        quality.temporal_assessment
        .redundant_endpoint_limitations
    )

    changed_limitation = replace(
        limitation,
        source_event_index=999,
    )

    changed = replace_temporal(
        quality,
        redundant_endpoint_limitations=(
            changed_limitation,
        ),
    )

    with pytest.raises(
        ValueError,
        match="invalid occurrence reference",
    ):

        prepare_temporal_mining_context(
            context, changed
        )
