"""Application registry and capability projection verification."""

import runpy

from pathlib import Path

import pytest

from pydantic import ValidationError

from core.mining.capability_projection import (
    project_execution_capabilities,
)

from core.mining.registry import (
    EVENT_ALGORITHMS,
    OCCURRENCE_ALGORITHMS,
    IMPLEMENTED_CAPABILITIES,
    NOT_IMPLEMENTED_CAPABILITIES,
)

from core.models.capabilities import (
    Capability,
    CapabilityReport,
    ImplementationStatus,
)


HERE = Path(__file__).resolve().parent

RG = runpy.run_path(
    str(HERE / "test_resource_grouping.py")
)

TC = RG["TC"]
DFG = RG["DFG"]

EXECUTION_REF = "synthetic-application-execution-report"


EXPECTED_EVENT_CAPABILITIES = {
    Capability.FREQUENCY_DFG,
    Capability.PROCESS_VARIANTS,
    Capability.OBSERVED_REPETITIONS,
    Capability.INTER_EVENT_GAPS,
    Capability.OBSERVED_CASE_SPAN,
    Capability.RESOURCE_GROUPING,
}


EXPECTED_OCCURRENCE_CAPABILITIES = {
    Capability.PROCESSING_DURATION,
    Capability.QUEUE_WAITING_TIME,
}


EXPECTED_NOT_IMPLEMENTED = {
    Capability.WAITING_TIME_DYNAMICS,
    Capability.QUEUE_LENGTH,
    Capability.RESOURCE_UTILIZATION,
    Capability.CAPACITY_BOTTLENECK_ASSESSMENT,
}


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


def original_report(ingestion):

    _, quality = TC["prepare"](ingestion)

    return quality.capability_report


@pytest.fixture
def original(helpers):

    return original_report(
        RG["inline_ingestion"](helpers)
    )


def project(report, reference=EXECUTION_REF):

    return project_execution_capabilities(
        report,
        execution_capability_report_ref=reference,
    )


def assessments(report):

    return {
        item.capability: item
        for item in report.assessments
    }


# =========================================================
# APPLICATION REGISTRY
# =========================================================


def test_registry_inventory_is_complete_and_disjoint():

    assert set(EVENT_ALGORITHMS) == (
        EXPECTED_EVENT_CAPABILITIES
    )

    assert set(OCCURRENCE_ALGORITHMS) == (
        EXPECTED_OCCURRENCE_CAPABILITIES
    )

    assert not (
        set(EVENT_ALGORITHMS)
        & set(OCCURRENCE_ALGORITHMS)
    )

    assert IMPLEMENTED_CAPABILITIES == (
        EXPECTED_EVENT_CAPABILITIES
        | EXPECTED_OCCURRENCE_CAPABILITIES
    )

    assert NOT_IMPLEMENTED_CAPABILITIES == (
        EXPECTED_NOT_IMPLEMENTED
    )

    assert not (
        IMPLEMENTED_CAPABILITIES
        & NOT_IMPLEMENTED_CAPABILITIES
    )

    assert (
        IMPLEMENTED_CAPABILITIES
        | NOT_IMPLEMENTED_CAPABILITIES
    ) == set(Capability)

    assert len(IMPLEMENTED_CAPABILITIES) == 8

    assert len(NOT_IMPLEMENTED_CAPABILITIES) == 4


def test_registry_matches_verified_algorithms():

    # The previously verified test-only registry provides
    # an independent comparison for the application registry.

    assert dict(EVENT_ALGORITHMS) == (
        RG["EVENT_ALGORITHMS"]
    )

    assert dict(OCCURRENCE_ALGORITHMS) == (
        RG["OCCURRENCE_ALGORITHMS"]
    )

    assert all(
        callable(algorithm)
        for algorithm
        in EVENT_ALGORITHMS.values()
    )

    assert all(
        callable(algorithm)
        for algorithm
        in OCCURRENCE_ALGORITHMS.values()
    )


@pytest.mark.parametrize(
    "registry",
    [EVENT_ALGORITHMS, OCCURRENCE_ALGORITHMS],
)
def test_registry_cannot_be_modified_in_place(
    registry,
):

    before = dict(registry)

    capability = next(iter(registry))

    with pytest.raises(TypeError):

        registry[capability] = None

    assert dict(registry) == before


# =========================================================
# PROJECTION OF REAL CAPABILITY REPORTS
# =========================================================


@pytest.mark.parametrize(
    "profile",
    [
        "completion_only",
        "inline",
        "lifecycle",
        "partial_resources",
        "missing_resource_role",
    ],
)
def test_projection_preserves_every_evidence_assessment(
    helpers, profile,
):

    if profile == "completion_only":

        ingestion = DFG["ingest_rows"](
            helpers,
            DFG["REFERENCE_ROWS"],
        )

    elif profile == "inline":

        ingestion = RG["inline_ingestion"](helpers)

    elif profile == "lifecycle":

        ingestion = RG["lifecycle_ingestion"](helpers)

    else:

        role = (
            "machine"
            if profile == "partial_resources"
            else None
        )

        ingestion = RG["ingest"](
            helpers,
            RG["REFERENCE_ROWS"],
            role=role,
        )

    original = original_report(ingestion)

    before = original.model_dump_json()

    execution = project(original)

    assert execution is not original

    assert original.model_dump_json() == before

    assert execution.capability_report_ref == (
        EXECUTION_REF
    )

    assert execution.capability_report_ref != (
        original.capability_report_ref
    )

    assert execution.provenance == original.provenance

    assert len(execution.assessments) == 12

    assert tuple(
        item.capability
        for item in execution.assessments
    ) == tuple(
        item.capability
        for item in original.assessments
    )

    assert (
        execution.model_dump(
            exclude={
                "capability_report_ref",
                "assessments",
            }
        )
        == original.model_dump(
            exclude={
                "capability_report_ref",
                "assessments",
            }
        )
    )

    original_entries = assessments(original)

    execution_entries = assessments(execution)

    for capability in Capability:

        source = original_entries[capability]

        target = execution_entries[capability]

        assert source.implementation_status == (
            ImplementationStatus.NOT_IMPLEMENTED
        )

        assert source.model_dump(
            exclude={"implementation_status"}
        ) == target.model_dump(
            exclude={"implementation_status"}
        )

        expected = (
            ImplementationStatus.IMPLEMENTED

            if capability in IMPLEMENTED_CAPABILITIES

            else ImplementationStatus.NOT_IMPLEMENTED
        )

        assert target.implementation_status == expected

    assert sum(
        item.implementation_status
        == ImplementationStatus.IMPLEMENTED
        for item in execution.assessments
    ) == 8

    assert sum(
        item.implementation_status
        == ImplementationStatus.NOT_IMPLEMENTED
        for item in execution.assessments
    ) == 4


# =========================================================
# REPORT REFERENCES AND INVALID INPUTS
# =========================================================


def test_execution_report_requires_distinct_reference(
    original,
):

    with pytest.raises(
        ValueError,
        match="requires a distinct reference",
    ):

        project(
            original,
            original.capability_report_ref,
        )


@pytest.mark.parametrize(
    "reference",
    [None, "", "   ", 42],
)
def test_invalid_execution_reference_rejected(
    original,
    reference,
):

    with pytest.raises(ValidationError):

        project(original, reference)


@pytest.mark.parametrize(
    "invalid",
    [None, {}, []],
)
def test_non_report_input_rejected(invalid):

    with pytest.raises(
        TypeError,
        match="Expected a CapabilityReport",
    ):

        project(invalid)


def test_invalid_internal_report_is_revalidated(original):

    modified = original.model_copy(
        update={
            "assessments": original.assessments[:-1],
        }
    )

    with pytest.raises(ValidationError):

        project(modified)


# =========================================================
# IMPLEMENTATION CONSISTENCY
# =========================================================


def report_with_implemented_capability(
    original,
    capability,
):

    payload = original.model_dump(
        mode="python"
    )

    for item in payload["assessments"]:

        if item["capability"] == capability:

            item["implementation_status"] = (
                ImplementationStatus.IMPLEMENTED
            )

    return CapabilityReport.model_validate(payload)


def test_projection_cannot_downgrade_implementation(
    original,
):

    inconsistent = report_with_implemented_capability(
        original,
        Capability.QUEUE_LENGTH,
    )

    with pytest.raises(
        ValueError,
        match="cannot downgrade",
    ):

        project(inconsistent)


def test_existing_supported_implementation_is_preserved(
    original,
):

    already_implemented = (
        report_with_implemented_capability(
            original,
            Capability.FREQUENCY_DFG,
        )
    )

    before = already_implemented.model_dump_json()

    execution = project(already_implemented)

    assert assessments(execution)[
        Capability.FREQUENCY_DFG
    ].implementation_status == (
        ImplementationStatus.IMPLEMENTED
    )

    assert already_implemented.model_dump_json() == (
        before
    )


# =========================================================
# REPRODUCIBILITY
# =========================================================


def test_projection_is_deterministic_and_serializable(
    original,
):

    first = project(original)

    second = project(original)

    assert first == second

    serialized = first.model_dump_json()

    assert second.model_dump_json() == serialized

    restored = CapabilityReport.model_validate_json(
        serialized
    )

    assert restored == first

    assert restored.model_dump_json() == serialized
