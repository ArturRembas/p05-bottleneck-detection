"""Defensive consistency checks for temporal mining contexts.

These tests deliberately modify internal application objects.

They exercise existing defensive controls without treating
internal model validation as an authentication mechanism.
"""

import runpy

from dataclasses import replace
from pathlib import Path

import pytest

from core.mining.context import prepare_mining_context

from core.mining.temporal_context import (
    prepare_temporal_mining_context,
)

from core.models.capabilities import (
    Capability,
    CapabilityReport,
    ImplementationStatus,
)


HERE = Path(__file__).resolve().parent

TC = runpy.run_path(
    str(HERE / "test_temporal_mining_context.py")
)


PROCESSING = Capability.PROCESSING_DURATION

WAITING = Capability.QUEUE_WAITING_TIME


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


@pytest.fixture
def clean(helpers):

    return TC["prepare"](
        TC["lifecycle_ingestion"](helpers)
    )


@pytest.fixture
def invalid_start(helpers):

    return TC["prepare"](
        TC["lifecycle_ingestion"](
            helpers,
            invalid_redundant=True,
        )
    )


@pytest.fixture
def inline(helpers):

    return TC["prepare"](
        TC["inline_ingestion"](helpers)
    )


def replace_limitations(quality, limitations):

    return replace(
        quality,
        temporal_assessment=replace(
            quality.temporal_assessment,
            redundant_endpoint_limitations=limitations,
        ),
    )


def modified_report(
    report,
    capability,
    **changes,
):

    payload = report.model_dump(
        mode="python"
    )

    matches = [
        item
        for item in payload["assessments"]
        if item["capability"] == capability
    ]

    assert len(matches) == 1

    matches[0].update(changes)

    return CapabilityReport.model_validate(
        payload
    )


def replace_quality_report_assessments(
    quality,
    report,
):

    entries = {
        item.capability: item
        for item in report.assessments
    }

    temporal = replace(
        quality.temporal_assessment,
        assessments=tuple(
            entries[item.capability]
            for item in quality.temporal_assessment.assessments
        ),
    )

    return replace(
        quality,
        capability_report=report,
        temporal_assessment=temporal,
    )


def modify_consistent_temporal_assessments(
    mining,
    quality,
    **changes,
):
    """Modify both report projections and temporal assessment.

    This preserves their mutual consistency to exercise
    deeper checks against actual occurrence evidence.
    """

    original = modified_report(
        quality.capability_report,
        PROCESSING,
        **changes,
    )

    execution = modified_report(
        mining.capability_report,
        PROCESSING,
        **changes,
    )

    modified_quality = (
        replace_quality_report_assessments(
            quality,
            original,
        )
    )

    modified_mining = replace(
        mining,
        capability_report=execution,
    )

    return modified_mining, modified_quality


# =========================================================
# ORIGINAL INGESTION REFERENCE
# =========================================================


def test_prepared_context_retains_original_ingestion(
    helpers,
):

    ingestion = TC["lifecycle_ingestion"](
        helpers,
        invalid_redundant=True,
    )

    mining, quality = TC["prepare"](
        ingestion
    )

    prepared = prepare_temporal_mining_context(
        mining,
        quality,
    )

    assert mining.source_ingestion is ingestion

    assert prepared.mining_context.source_ingestion is (
        ingestion
    )

    assert mining.log is ingestion.canonical_log

    assert mining.mapping_context == (
        ingestion.mapping_context
    )

    assert mining.source_ingestion.diagnostics == (
        quality.quality_report.ingestion_diagnostics
    )

    assert prepared.temporal_assessment is (
        quality.temporal_assessment
    )


# =========================================================
# PROVENANCE CONSISTENCY
# =========================================================


def test_incompatible_quality_provenance_rejected(
    clean,
):

    mining, quality = clean

    provenance = quality.quality_report.provenance

    assert "quality_report_ref" in (
        type(provenance).model_fields
    )

    altered_provenance = provenance.model_copy(
        update={
            "quality_report_ref": (
                "different-synthetic-quality-reference"
            ),
        }
    )

    assert altered_provenance != provenance

    altered_quality_report = (
        quality.quality_report.model_copy(
            update={
                "provenance": altered_provenance,
            }
        )
    )

    modified_quality = replace(
        quality,
        quality_report=altered_quality_report,
    )

    assert modified_quality.capability_report == (
        quality.capability_report
    )

    with pytest.raises(
        ValueError,
        match="Temporal assessment provenance differs",
    ):

        prepare_temporal_mining_context(
            mining,
            modified_quality,
        )


# =========================================================
# IMPLEMENTATION PROJECTION
# =========================================================


def test_temporal_projection_cannot_downgrade(
    clean,
):

    mining, quality = clean

    original = modified_report(
        quality.capability_report,
        PROCESSING,
        implementation_status=(
            ImplementationStatus.IMPLEMENTED
        ),
    )

    changed = replace_quality_report_assessments(
        quality,
        original,
    )

    assert mining.assessment_for(
        PROCESSING
    ).implementation_status == (
        ImplementationStatus.NOT_IMPLEMENTED
    )

    with pytest.raises(
        ValueError,
        match="cannot downgrade implementation",
    ):

        prepare_temporal_mining_context(
            mining,
            changed,
        )


# =========================================================
# REDUNDANT ENDPOINT FIELD CONSISTENCY
# =========================================================


def test_redundant_limitation_cannot_reference_primary_field(
    invalid_start,
):

    mining, quality = invalid_start

    limitation, = (
        quality.temporal_assessment
        .redundant_endpoint_limitations
    )

    primary_field = type(limitation.field)(
        "timestamp"
    )

    altered = replace(
        limitation,
        field=primary_field,
    )

    changed = replace_limitations(
        quality,
        (altered,),
    )

    with pytest.raises(
        ValueError,
        match="invalid source field",
    ):

        prepare_temporal_mining_context(
            mining,
            changed,
        )


def test_redundant_limitation_cannot_reference_valid_value(
    invalid_start,
    inline,
):

    _, invalid_quality = invalid_start

    mining, quality = inline

    limitation, = (
        invalid_quality.temporal_assessment
        .redundant_endpoint_limitations
    )

    event = next(
        event
        for event in mining.log.events
        if event.source_event_index == 0
    )

    assert event.start_timestamp is not None

    altered = replace(
        limitation,
        source_event_index=0,
        occurrence_anchor=0,
    )

    changed = replace_limitations(
        quality,
        (altered,),
    )

    with pytest.raises(
        ValueError,
        match="invalid source field",
    ):

        prepare_temporal_mining_context(
            mining,
            changed,
        )


# =========================================================
# TEMPORAL COVERAGE UNIT
# =========================================================


@pytest.mark.parametrize(
    "coverage",
    [
        None,
        {
            "unit": "event",
            "eligible_count": 1,
            "denominator": 1,
        },
    ],
    ids=[
        "missing-coverage",
        "event-instead-of-occurrence",
    ],
)
def test_temporal_coverage_requires_occurrence_unit(
    invalid_start,
    coverage,
):

    mining, quality = invalid_start

    changed_mining, changed_quality = (
        modify_consistent_temporal_assessments(
            mining,
            quality,
            coverage=coverage,
        )
    )

    with pytest.raises(
        ValueError,
        match="requires occurrence coverage",
    ):

        prepare_temporal_mining_context(
            changed_mining,
            changed_quality,
        )


# =========================================================
# TEMPORAL POPULATION DENOMINATOR
# =========================================================


@pytest.mark.parametrize(
    "denominator",
    [2, None],
    ids=[
        "incorrect-known-population",
        "incorrect-unknown-population",
    ],
)
def test_temporal_denominator_must_match_occurrences(
    invalid_start,
    denominator,
):

    mining, quality = invalid_start

    assessment = mining.assessment_for(
        PROCESSING
    )

    assert assessment.coverage.denominator == 1

    assert assessment.coverage.eligible_count == 1

    assert assessment.evidence_status == "partial"

    changed_mining, changed_quality = (
        modify_consistent_temporal_assessments(
            mining,
            quality,
            coverage={
                "unit": "occurrence",
                "eligible_count": 1,
                "denominator": denominator,
            },
        )
    )

    with pytest.raises(
        ValueError,
        match="denominator differs from occurrence evidence",
    ):

        prepare_temporal_mining_context(
            changed_mining,
            changed_quality,
        )
