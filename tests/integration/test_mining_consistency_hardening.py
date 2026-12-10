"""Defensive verification and integrated result consistency tests."""

import runpy

from dataclasses import replace
from pathlib import Path

import pytest

from pydantic import ValidationError

from core.mining.result_verification import (
    SourceEvidenceVerifier,
)

from core.models.capabilities import Capability

from core.models.mining_result import MiningResult


HERE = Path(__file__).resolve().parent

SV = runpy.run_path(
    str(HERE / "test_source_evidence_verification.py")
)

MS = SV["MS"]
RG = SV["RG"]

run = SV["run"]

prepare_verifier = SV["prepare_verifier"]

replace_text = SV["replace_text"]


PROCESSING = Capability.PROCESSING_DURATION
VARIANTS = Capability.PROCESS_VARIANTS
RESOURCES = Capability.RESOURCE_GROUPING


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


@pytest.fixture
def ingestion(helpers):

    return RG["lifecycle_ingestion"](helpers)


@pytest.fixture
def verifier(ingestion):

    return prepare_verifier(ingestion)


# =========================================================
# VERIFIER CONSTRUCTION
# =========================================================


def test_verifier_requires_mining_context(verifier):

    with pytest.raises(
        TypeError,
        match="Expected a MiningContext",
    ):

        SourceEvidenceVerifier(
            None,
            verifier.temporal,
        )


def test_verifier_requires_temporal_context(verifier):

    with pytest.raises(
        TypeError,
        match="Expected a TemporalMiningContext",
    ):

        SourceEvidenceVerifier(
            verifier.mining,
            None,
        )


def test_verifier_requires_same_prepared_context(
    verifier,
):

    equivalent = replace(verifier.mining)

    assert equivalent == verifier.mining

    assert equivalent is not verifier.mining

    with pytest.raises(
        ValueError,
        match="Verification contexts must match",
    ):

        SourceEvidenceVerifier(
            equivalent,
            verifier.temporal,
        )


def test_unknown_capability_lookup_raises_key_error(
    ingestion,
):

    result = run(ingestion).mining_result

    with pytest.raises(KeyError):

        result.outcome_for(
            "synthetic-unknown-capability"
        )


# =========================================================
# CONTROLLED PARTIAL EXECUTION RESULTS
# =========================================================


def reduced_result(result, completed):
    """Preserve selected completed outcomes.

    Other implemented analyses are explicitly marked
    as failed, rather than silently removed.

    This exercises integrated validation when independent
    analyses are unavailable because of execution failures.
    """

    payload = result.model_dump(mode="python")

    for outcome in payload["outcomes"]:

        capability = outcome["assessment"]["capability"]

        if (
            outcome["status"] == "completed"
            and capability not in completed
        ):

            outcome["status"] = "failed"

            outcome["failure_code"] = "execution_error"

            outcome["result"] = None

    reduced = MiningResult.model_validate(payload)

    assert {
        item.capability
        for item in reduced.outcomes
        if item.is_completed
    } == set(completed)

    return reduced


def replace_result(result, capability, altered):

    original = result.outcome_for(capability).result

    assert type(altered) is type(original)

    assert altered != original

    payload = result.model_dump(mode="python")

    matches = [
        item
        for item in payload["outcomes"]
        if item["assessment"]["capability"] == capability
    ]

    assert len(matches) == 1

    matches[0]["result"] = altered.model_dump(
        mode="python"
    )

    return MiningResult.model_validate(payload)


def altered_text_result(result, old, new):

    return type(result).model_validate(
        replace_text(
            result.model_dump(mode="python"),
            old,
            new,
        )
    )


# =========================================================
# CROSS-RESULT CASE POPULATION
# =========================================================


def test_combined_references_cannot_exceed_case_population(
    helpers,
):

    ingestion = RG["ingest"](
        helpers,
        [
            (
                "0001", "Welding", RG["COMPLETE"],
                "W01", RG["START"], RG["QUEUE"], "",
            ),
            (
                "0002", "Welding", RG["COMPLETE"],
                "W02", RG["START"], RG["QUEUE"], "",
            ),
            (
                "0001", "Inspection", RG["COMPLETE"],
                "I01", "", "", "M01",
            ),
        ],
        optional_fields=(
            "activity_instance_id",
            "start_timestamp",
            "queue_entry",
            "resource_id",
        ),
    )

    result = run(ingestion).mining_result

    assert result.event_count == 3

    assert result.case_count == 2

    assert result.outcome_for(
        PROCESSING
    ).result.support.eligible_count == 2

    grouping = result.outcome_for(RESOURCES).result

    assert grouping.support.eligible_count == 1

    reduced = reduced_result(
        result,
        {PROCESSING, RESOURCES},
    )

    altered = altered_text_result(
        grouping,
        "0001",
        "9999",
    )

    assert altered.support == grouping.support

    # Individual results remain valid, but together
    # refer to three cases although the log has two.

    with pytest.raises(
        ValidationError,
        match="Cross-result references exceed case population",
    ):

        replace_result(
            reduced,
            RESOURCES,
            altered,
        )


# =========================================================
# CROSS-RESULT VARIANT REFERENCES
# =========================================================


def test_occurrence_reference_requires_known_variant_case(
    ingestion,
):

    result = run(ingestion).mining_result

    reduced = reduced_result(
        result,
        {PROCESSING, VARIANTS},
    )

    variants = reduced.outcome_for(VARIANTS).result

    altered = altered_text_result(
        variants,
        "0001",
        "9999",
    )

    assert altered.support == variants.support

    with pytest.raises(
        ValidationError,
        match="Source reference identifies an unknown case",
    ):

        replace_result(
            reduced,
            VARIANTS,
            altered,
        )


def test_occurrence_references_require_variant_activity(
    ingestion,
):

    result = run(ingestion).mining_result

    reduced = reduced_result(
        result,
        {PROCESSING, VARIANTS},
    )

    variants = reduced.outcome_for(VARIANTS).result

    altered = altered_text_result(
        variants,
        "Welding",
        "DifferentActivity",
    )

    assert altered.support == variants.support

    with pytest.raises(
        ValidationError,
        match="Source references exceed variant activity population",
    ):

        replace_result(
            reduced,
            VARIANTS,
            altered,
        )
