"""Regression tests for temporal limitation inventory integrity.

Diagnostic mutations must be rejected during temporal
context preparation, before analytical dispatch.
"""

import runpy

from dataclasses import replace
from pathlib import Path

import pytest

from core.mining.processing_duration import (
    analyze_processing_duration,
)

from core.mining.queue_waiting_time import (
    analyze_queue_waiting_time,
)

from core.mining.temporal_context import (
    prepare_temporal_mining_context,
)

from core.models.capabilities import Capability


HERE = Path(__file__).resolve().parent

TC = runpy.run_path(
    str(HERE / "test_temporal_mining_context.py")
)

QW = runpy.run_path(
    str(HERE / "test_queue_waiting_time.py")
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
def invalid_queue(helpers):

    return TC["prepare"](
        QW["invalid_redundant_queue_ingestion"](
            helpers
        )
    )


def limitations(quality):

    return (
        quality.temporal_assessment
        .redundant_endpoint_limitations
    )


def modify_limitations(quality, inventory):

    modified_temporal = replace(
        quality.temporal_assessment,
        redundant_endpoint_limitations=inventory,
    )

    return replace(
        quality,
        temporal_assessment=modified_temporal,
    )


MUTATIONS = (
    "TE-07a-omitted-start-limitation",
    "TE-07b-omitted-queue-limitation",
    "TE-08a-artificial-start-limitation",
    "TE-08b-artificial-queue-limitation",
    "TE-09a-start-limitation-processing-only",
    "TE-09b-start-limitation-waiting-only",
    "TE-04a-queue-limitation-includes-processing",
    "TE-04b-unsupported-capability",
    "TE-10a-artificial-diagnostic-code",
    "TE-10b-missing-value-diagnostic-code",
    "TE-11-duplicated-limitation",
)


# =========================================================
# VALID BASELINES MUST REMAIN UNCHANGED
# =========================================================


@pytest.mark.parametrize(
    ("profile", "processing_status", "waiting_status"),
    [
        ("clean", "available", "available"),
        ("invalid_start", "partial", "partial"),
        ("invalid_queue", "available", "partial"),
    ],
)
def test_valid_temporal_limitation_inventory(
    request,
    profile,
    processing_status,
    waiting_status,
):

    mining, quality = request.getfixturevalue(profile)

    context = prepare_temporal_mining_context(
        mining,
        quality,
    )

    processing = analyze_processing_duration(context)

    waiting = analyze_queue_waiting_time(context)

    for result, status, duration in (
        (processing, processing_status, 600),
        (waiting, waiting_status, 300),
    ):

        target, = result.activities

        assert target.activity == "Welding"

        assert result.support.evidence_status == status

        assert target.support.evidence_status == status

        assert result.support.eligible_count == 1

        assert target.support.eligible_count == 1

        assert result.support.denominator == 1

        assert target.support.denominator == 1

        assert result.support.coverage_ratio == 1.0

        assert target.support.coverage_ratio == 1.0

        assert target.statistics.mean_seconds == duration

        if status == "partial":

            assert target.support.limitations

        else:

            assert target.support.limitations == ()

    assert context.temporal_assessment == (
        quality.temporal_assessment
    )


# =========================================================
# DIAGNOSTIC MUTATIONS CONVERTED TO CONFORMANCE TESTS
# =========================================================


@pytest.mark.parametrize("mutation", MUTATIONS)
def test_inconsistent_limitation_inventory_rejected(
    clean,
    invalid_start,
    invalid_queue,
    mutation,
):

    clean_mining, clean_quality = clean

    start_mining, start_quality = invalid_start

    queue_mining, queue_quality = invalid_queue

    start, = limitations(start_quality)

    queue, = limitations(queue_quality)

    assert limitations(clean_quality) == ()

    assert set(start.capabilities) == {
        PROCESSING,
        WAITING,
    }

    assert set(queue.capabilities) == {
        WAITING,
    }

    mining = start_mining
    quality = start_quality

    if mutation.startswith("TE-07a"):

        inventory = ()

    elif mutation.startswith("TE-07b"):

        mining = queue_mining
        quality = queue_quality
        inventory = ()

    elif mutation.startswith("TE-08a"):

        mining = clean_mining
        quality = clean_quality
        inventory = (start,)

    elif mutation.startswith("TE-08b"):

        mining = clean_mining
        quality = clean_quality
        inventory = (queue,)

    elif mutation.startswith("TE-09a"):

        inventory = (
            replace(
                start,
                capabilities=(PROCESSING,),
            ),
        )

    elif mutation.startswith("TE-09b"):

        inventory = (
            replace(
                start,
                capabilities=(WAITING,),
            ),
        )

    elif mutation.startswith("TE-04a"):

        mining = queue_mining
        quality = queue_quality

        inventory = (
            replace(
                queue,
                capabilities=(PROCESSING, WAITING),
            ),
        )

    elif mutation.startswith("TE-04b"):

        inventory = (
            replace(
                start,
                capabilities=(Capability.FREQUENCY_DFG,),
            ),
        )

    elif mutation.startswith("TE-10a"):

        inventory = (
            replace(
                start,
                diagnostic_code=(
                    "SYNTHETIC_UNRELATED_DIAGNOSTIC"
                ),
            ),
        )

    elif mutation.startswith("TE-10b"):

        inventory = (
            replace(
                start,
                diagnostic_code="SOURCE_VALUE_MISSING",
            ),
        )

    elif mutation.startswith("TE-11"):

        inventory = (start, start)

    else:

        pytest.fail("Unknown diagnostic mutation")

    assert inventory != limitations(quality)

    modified = modify_limitations(
        quality,
        inventory,
    )

    # Only the structured limitation inventory has changed.

    assert modified.capability_report == (
        quality.capability_report
    )

    assert modified.quality_report == (
        quality.quality_report
    )

    assert modified.temporal_assessment.occurrences == (
        quality.temporal_assessment.occurrences
    )

    assert modified.temporal_assessment.mapping_context == (
        quality.temporal_assessment.mapping_context
    )

    assert modified.temporal_assessment.assessments == (
        quality.temporal_assessment.assessments
    )

    # The inconsistency must be rejected at the context
    # boundary, not by a later analytical result validator.

    with pytest.raises(
        ValueError,
        match="(?i)redundant endpoint limitation",
    ):

        prepare_temporal_mining_context(
            mining,
            modified,
        )


# =========================================================
# ORIGINAL INGESTION DIAGNOSTIC CONSERVATION
# =========================================================


@pytest.mark.parametrize(
    "remove_inventory",
    [False, True],
)
def test_original_ingestion_diagnostics_cannot_be_replaced(
    clean,
    invalid_start,
    remove_inventory,
):

    _, clean_quality = clean

    mining, quality = invalid_start

    original_diagnostics = (
        quality.quality_report.ingestion_diagnostics
    )

    clean_diagnostics = (
        clean_quality.quality_report.ingestion_diagnostics
    )

    assert original_diagnostics != clean_diagnostics

    assert (
        mining.source_ingestion.diagnostics
        == original_diagnostics
    )

    altered_report = quality.quality_report.model_copy(
        update={
            "ingestion_diagnostics": clean_diagnostics,
        }
    )

    altered = replace(
        quality,
        quality_report=altered_report,
    )

    if remove_inventory:

        altered = modify_limitations(
            altered,
            (),
        )

    assert altered.capability_report == (
        quality.capability_report
    )

    assert altered.temporal_assessment.occurrences == (
        quality.temporal_assessment.occurrences
    )

    with pytest.raises(
        ValueError,
        match="Ingestion diagnostics differ",
    ):

        prepare_temporal_mining_context(
            mining,
            altered,
        )

    assert (
        mining.source_ingestion.diagnostics
        == original_diagnostics
    )
