"""End-to-end structural analysis verification."""

import runpy
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.mining import variants, repetitions

from core.mining.context import prepare_mining_context

from core.mining.frequency_dfg import analyze_frequency_dfg

from core.mining.pm4py_adapter import (
    InvalidDiscoveryResultError,
    MiningExecutionError,
)

from core.models.capabilities import (
    Capability,
    CapabilityReport,
)

from core.models.mining import (
    ProcessVariantsResult,
    ObservedRepetitionsResult,
)

from core.models.mining_outcomes import AnalysisOutcome
from core.models.mining_result import MiningResult


HERE = Path(__file__).resolve().parent

DFG = runpy.run_path(
    str(HERE / "test_frequency_dfg.py")
)

T0 = DFG["T0"]
T1 = DFG["T1"]
T2 = DFG["T2"]

REFERENCE_ROWS = DFG["REFERENCE_ROWS"]


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


def prepare(helpers, rows):

    return DFG["prepare"](helpers, rows)


@pytest.fixture
def reference_ingestion(helpers):

    return DFG["ingest_rows"](
        helpers,
        REFERENCE_ROWS,
    )


@pytest.fixture
def context(reference_ingestion):

    quality = DFG["assess"](
        reference_ingestion
    )

    return prepare_mining_context(
        reference_ingestion,
        quality.capability_report,
    )


def variant_inventory(result):

    return {
        item.activities: item.case_ids
        for item in result.variants
    }


def repetition_inventory(result):

    return {
        (item.case_id, item.activity):
            item.source_event_indices
        for item in result.repetitions
    }


# =========================================================
# PROCESS VARIANTS
# =========================================================


def test_reference_process_variants(context):

    result = variants.analyze_process_variants(context)

    assert result.event_count == 6
    assert result.case_count == 3

    assert variant_inventory(result) == {
        ("A", "B", "A"): ("0001",),
        ("A", "B"): ("0002",),
        ("C",): ("0003",),
    }

    assert result.support.eligible_count == 3
    assert result.support.denominator == 3
    assert result.support.distinct_case_count == 3
    assert result.support.coverage_ratio == 1.0
    assert result.support.evidence_status == "available"


def test_identical_variants_group_multiple_cases(helpers):

    ctx = prepare(helpers, [
        ("0007", "A", T0),
        ("0007", "B", T1),
        ("7", "A", T0),
        ("7", "B", T1),
    ])

    result = variants.analyze_process_variants(ctx)

    variant, = result.variants

    assert variant.activities == ("A", "B")
    assert variant.case_ids == ("0007", "7")
    assert variant.case_count == 2


def test_variant_delimiters_do_not_collide(helpers):

    ctx = prepare(helpers, [
        ("0001", "A,B", T0),
        ("0002", "A", T0),
        ("0002", "B", T1),
        ("0003", "Saldatura \u03b1", T0),
    ])

    result = variants.analyze_process_variants(ctx)

    assert variant_inventory(result) == {
        ("A,B",): ("0001",),
        ("A", "B"): ("0002",),
        ("Saldatura \u03b1",): ("0003",),
    }


# =========================================================
# OBSERVED REPETITIONS
# =========================================================


def test_reference_observed_repetitions(context):

    result = repetitions.analyze_observed_repetitions(
        context
    )

    assert result.event_count == 6
    assert result.case_count == 3

    assert repetition_inventory(result) == {
        ("0001", "A"): (0, 2),
    }

    item, = result.repetitions

    assert item.observation_count == 2
    assert item.repetition_count == 1

    assert result.total_repetition_count == 1

    assert result.support.eligible_count == 6
    assert result.support.denominator == 6
    assert result.support.distinct_case_count == 3
    assert result.support.coverage_ratio == 1.0
    assert result.support.evidence_status == "partial"
    assert result.support.limitations


@pytest.mark.parametrize(
    "rows",
    [
        [
            ("0001", "A", T0),
        ],
        [
            ("0001", "A", T0),
            ("0001", "B", T1),
            ("0002", "A", T0),
            ("0002", "B", T1),
        ],
    ],
)
def test_empty_repetition_inventory_is_valid(
    helpers, rows,
):

    ctx = prepare(helpers, rows)

    result = repetitions.analyze_observed_repetitions(
        ctx
    )

    assert result.repetitions == ()
    assert result.total_repetition_count == 0

    assert result.support.eligible_count == len(rows)
    assert result.support.coverage_ratio == 1.0

    assert result.support.evidence_status == "partial"


def test_repetition_references_are_source_ordered(helpers):

    ctx = prepare(helpers, [
        ("0001", "A", T2),
        ("0001", "B", T1),
        ("0001", "A", T0),
        ("0001", "A", T1),
    ])

    result = repetitions.analyze_observed_repetitions(
        ctx
    )

    assert repetition_inventory(result) == {
        ("0001", "A"): (0, 2, 3),
    }

    assert result.total_repetition_count == 2


def test_same_label_in_different_cases_is_not_repetition(
    helpers,
):

    ctx = prepare(helpers, [
        ("0001", "A", T0),
        ("0002", "A", T1),
    ])

    result = repetitions.analyze_observed_repetitions(
        ctx
    )

    assert result.repetitions == ()
    assert result.case_count == 2


def test_multiple_repetition_groups(helpers):

    ctx = prepare(helpers, [
        ("0001", "A", T0),
        ("0001", "B", T0),
        ("0001", "A", T1),
        ("0001", "B", T1),
        ("0001", "A", T2),
        ("0002", "A", T0),
        ("0002", "A", T1),
    ])

    result = repetitions.analyze_observed_repetitions(
        ctx
    )

    assert repetition_inventory(result) == {
        ("0001", "A"): (0, 2, 4),
        ("0001", "B"): (1, 3),
        ("0002", "A"): (5, 6),
    }

    assert result.total_repetition_count == 4


# =========================================================
# SHARED SEMANTIC LIMITATIONS
# =========================================================


def test_ties_and_potential_duplicates_are_preserved(
    helpers,
):

    ctx = prepare(helpers, [
        ("0001", "Z", T0),
        ("0001", "A", T0),
        ("0001", "A", T0),
        ("0001", "B", T1),
    ])

    observed_variants = (
        variants.analyze_process_variants(ctx)
    )

    observed_repetitions = (
        repetitions.analyze_observed_repetitions(ctx)
    )

    assert variant_inventory(observed_variants) == {
        ("Z", "A", "A", "B"): ("0001",),
    }

    assert repetition_inventory(observed_repetitions) == {
        ("0001", "A"): (1, 2),
    }

    assert observed_variants.event_count == 4
    assert observed_repetitions.event_count == 4

    for result in (
        observed_variants,
        observed_repetitions,
    ):

        assert result.support.evidence_status == "partial"
        assert result.support.coverage_ratio == 1.0
        assert result.support.limitations


ALGORITHMS = (
    (
        Capability.PROCESS_VARIANTS,
        variants.analyze_process_variants,
        ProcessVariantsResult,
        "process-variants",
    ),
    (
        Capability.OBSERVED_REPETITIONS,
        repetitions.analyze_observed_repetitions,
        ObservedRepetitionsResult,
        "observed-repetitions",
    ),
)


@pytest.mark.parametrize(
    "capability, analyze, model, algorithm_id",
    ALGORITHMS,
)
def test_assessment_and_provenance_preserved(
    context, capability, analyze, model, algorithm_id,
):

    assessment = context.assessment_for(capability)

    result = analyze(context)

    assert result.support.coverage == assessment.coverage

    assert (
        result.support.evidence_status
        == assessment.evidence_status
    )

    assert result.support.limitations == (
        assessment.limitations
    )

    assert result.provenance.view == "canonical_event"

    assert result.provenance.algorithm_id == algorithm_id

    assert result.provenance.algorithm_version == "0.1.0"

    assert result.provenance.canonical_log_sha256 == (
        context.mapping_context.canonical_log_sha256
    )

    assert result.provenance.mapping_revision_fingerprint == (
        context.mapping_context.revision_fingerprint
    )

    assert result.provenance.quality_provenance == (
        context.capability_report.provenance
    )

    assert result.provenance.capability_report_ref == (
        context.capability_report.capability_report_ref
    )

    assert assessment.implementation_status == (
        "not_implemented"
    )


# =========================================================
# INVALID INPUTS AND ASSESSMENTS
# =========================================================


@pytest.mark.parametrize(
    "capability, analyze, model, algorithm_id",
    ALGORITHMS,
)
def test_non_context_input_rejected(
    capability, analyze, model, algorithm_id,
):

    with pytest.raises(
        TypeError,
        match="Expected a prepared MiningContext",
    ):

        analyze(None)


def modified_context(
    ingestion,
    context,
    capability,
    **changes,
):

    payload = context.capability_report.model_dump(
        mode="python"
    )

    for assessment in payload["assessments"]:

        if assessment["capability"] == capability:

            assessment.update(changes)

    report = CapabilityReport.model_validate(payload)

    return prepare_mining_context(
        ingestion,
        report,
    )


@pytest.mark.parametrize(
    "capability, analyze, model, algorithm_id",
    ALGORITHMS,
)
def test_incompatible_evidence_unit_rejected(
    reference_ingestion,
    context,
    capability,
    analyze,
    model,
    algorithm_id,
):

    coverage = context.assessment_for(
        capability
    ).coverage.model_dump(mode="python")

    coverage["unit"] = "adjacent_pair"

    modified = modified_context(
        reference_ingestion,
        context,
        capability,
        coverage=coverage,
    )

    with pytest.raises(
        ValidationError,
        match="Incompatible structural evidence unit",
    ):

        analyze(modified)


@pytest.mark.parametrize(
    "capability, analyze, model, algorithm_id",
    ALGORITHMS,
)
def test_incompatible_population_rejected(
    reference_ingestion,
    context,
    capability,
    analyze,
    model,
    algorithm_id,
):

    coverage = context.assessment_for(
        capability
    ).coverage.model_dump(mode="python")

    coverage["eligible_count"] += 1
    coverage["denominator"] += 1

    modified = modified_context(
        reference_ingestion,
        context,
        capability,
        coverage=coverage,
    )

    with pytest.raises(ValidationError):

        analyze(modified)


@pytest.mark.parametrize(
    "error_type",
    [
        MiningExecutionError,
        InvalidDiscoveryResultError,
        MemoryError,
    ],
)
def test_variant_discovery_errors_propagate(
    monkeypatch, context, error_type,
):

    def fail(log):

        raise error_type("Synthetic injected failure")

    monkeypatch.setattr(
        variants,
        "discover_process_variants",
        fail,
    )

    with pytest.raises(error_type):

        variants.analyze_process_variants(context)


# =========================================================
# DETERMINISM AND SERIALIZATION
# =========================================================


@pytest.mark.parametrize(
    "capability, analyze, model, algorithm_id",
    ALGORITHMS,
)
def test_analysis_round_trip_and_reproducibility(
    context, capability, analyze, model, algorithm_id,
):

    before_log = context.log.model_dump_json()

    before_report = (
        context.capability_report.model_dump_json()
    )

    first = analyze(context)
    second = analyze(context)

    assert first == second

    serialized = first.model_dump_json()

    assert second.model_dump_json() == serialized

    restored = model.model_validate_json(serialized)

    assert restored == first

    assert restored.model_dump_json() == serialized

    assert context.log.model_dump_json() == before_log

    assert (
        context.capability_report.model_dump_json()
        == before_report
    )

    with pytest.raises(ValidationError):

        restored.case_count = 999


# =========================================================
# REAL CROSS-RESULT INTEGRATION
# =========================================================


def test_integrated_structural_mining_result(
    reference_ingestion,
    context,
):

    original = context.capability_report

    payload = original.model_dump(mode="python")

    payload["capability_report_ref"] = (
        "synthetic-structural-execution-report"
    )

    implemented = {
        Capability.FREQUENCY_DFG,
        Capability.PROCESS_VARIANTS,
        Capability.OBSERVED_REPETITIONS,
    }

    # Test-only implementation projection.
    # Production inventory belongs to WP-M2-05.11.

    for item in payload["assessments"]:

        if item["capability"] in implemented:

            item["implementation_status"] = "implemented"

    execution = CapabilityReport.model_validate(
        payload
    )

    execution_context = prepare_mining_context(
        reference_ingestion,
        execution,
    )

    algorithms = {
        Capability.FREQUENCY_DFG:
            analyze_frequency_dfg,

        Capability.PROCESS_VARIANTS:
            variants.analyze_process_variants,

        Capability.OBSERVED_REPETITIONS:
            repetitions.analyze_observed_repetitions,
    }

    outcomes = []

    for capability in Capability:

        assessment = execution_context.assessment_for(
            capability
        )

        algorithm = algorithms.get(capability)

        if algorithm is None:

            outcomes.append(
                AnalysisOutcome(
                    assessment=assessment,
                    status="skipped_not_implemented",
                )
            )

        else:

            outcomes.append(
                AnalysisOutcome(
                    assessment=assessment,
                    status="completed",
                    result=algorithm(execution_context),
                )
            )

    result = MiningResult(
        original_capability_report=original,
        execution_capability_report=execution,
        canonical_log_sha256=(
            context.mapping_context.canonical_log_sha256
        ),
        mapping_revision_fingerprint=(
            context.mapping_context.revision_fingerprint
        ),
        event_count=6,
        case_count=3,
        outcomes=tuple(outcomes),
    )

    assert len(result.outcomes) == 12

    assert not result.has_failures

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 3

    assert result.outcome_for(
        Capability.FREQUENCY_DFG
    ).result.adjacent_pair_count == 3

    assert len(
        result.outcome_for(
            Capability.PROCESS_VARIANTS
        ).result.variants
    ) == 3

    assert result.outcome_for(
        Capability.OBSERVED_REPETITIONS
    ).result.total_repetition_count == 1

    assert all(
        item.implementation_status == "not_implemented"
        for item in original.assessments
    )

    serialized = result.model_dump_json()

    restored = MiningResult.model_validate_json(
        serialized
    )

    assert restored == result
