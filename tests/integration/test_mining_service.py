"""Integrated deterministic mining service verification."""

import runpy

from dataclasses import FrozenInstanceError
from pathlib import Path
from types import MappingProxyType

import pytest

from pydantic import ValidationError

from core.mining import pm4py_adapter

from core.mining.pm4py_adapter import (
    InvalidDiscoveryResultError,
    MiningExecutionError,
)

from core.models.capabilities import Capability

from core.models.mining_result import MiningResult

from core.services import mining_service


HERE = Path(__file__).resolve().parent

RG = runpy.run_path(
    str(HERE / "test_resource_grouping.py")
)

QW = RG["QW"]
TC = RG["TC"]
DFG = RG["DFG"]

ORIGINAL_REF = "synthetic-service-original-report"

EXECUTION_REF = "synthetic-service-execution-report"


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


@pytest.fixture
def ingestion(helpers):

    return RG["inline_ingestion"](helpers)


def run(ingestion, **overrides):

    references = {
        "capability_report_ref": ORIGINAL_REF,
        "execution_capability_report_ref": EXECUTION_REF,
    }

    references.update(overrides)

    return mining_service.run_mining(
        ingestion,
        **references,
    )


def profile_ingestion(helpers, profile):

    if profile == "completion_only":

        return DFG["ingest_rows"](
            helpers,
            DFG["REFERENCE_ROWS"],
        )

    if profile == "singletons":

        return DFG["ingest_rows"](
            helpers,
            [
                ("0001", "A", DFG["T0"]),
                ("0002", "B", DFG["T1"]),
            ],
        )

    if profile == "inline":

        return RG["inline_ingestion"](helpers)

    if profile == "lifecycle":

        return RG["lifecycle_ingestion"](helpers)

    if profile == "uncorrelated":

        return TC["lifecycle_ingestion"](
            helpers,
            correlated=False,
        )

    if profile == "missing_completion":

        return QW["missing_completion_ingestion"](
            helpers
        )

    if profile == "invalid_redundant_queue":

        return QW["invalid_redundant_queue_ingestion"](
            helpers
        )

    return RG["ingest"](
        helpers,
        RG["REFERENCE_ROWS"],
        role=None,
    )


# =========================================================
# REAL APPLICATION SERVICE
# =========================================================


@pytest.mark.parametrize(
    (
        "profile",
        "expected_processing",
        "expected_waiting",
        "expected_resources",
    ),
    [
        ("completion_only", 0, 0, 0),
        ("singletons", 0, 0, 0),
        ("inline", 1, 1, 1),
        ("lifecycle", 1, 1, 3),
        ("uncorrelated", 0, 0, 0),
        ("missing_completion", 0, 1, 0),
        ("invalid_redundant_queue", 1, 1, 0),
        ("missing_resource_role", 0, 0, 0),
    ],
)
def test_real_service_profiles(
    helpers,
    profile,
    expected_processing,
    expected_waiting,
    expected_resources,
):

    ingestion = profile_ingestion(
        helpers,
        profile,
    )

    output = run(ingestion)

    result = output.mining_result

    assert not result.has_failures

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 8

    assert sum(
        item.status == "skipped_not_implemented"
        for item in result.outcomes
    ) == 4

    for capability, expected in (
        (
            Capability.PROCESSING_DURATION,
            expected_processing,
        ),
        (
            Capability.QUEUE_WAITING_TIME,
            expected_waiting,
        ),
        (
            Capability.RESOURCE_GROUPING,
            expected_resources,
        ),
    ):

        outcome = result.outcome_for(capability)

        assert outcome.is_completed

        assert outcome.result.support.eligible_count == (
            expected
        )

    assert result.event_count == len(
        ingestion.canonical_log.events
    )

    assert result.case_count == len({
        event.case_id
        for event in ingestion.canonical_log.events
    })

    assert result.original_capability_report == (
        output.quality_assessment.capability_report
    )

    assert result.original_capability_report.capability_report_ref == (
        ORIGINAL_REF
    )

    assert result.execution_capability_report.capability_report_ref == (
        EXECUTION_REF
    )

    if profile == "singletons":

        graph = result.outcome_for(
            Capability.FREQUENCY_DFG
        ).result

        assert graph.transitions == ()

        assert graph.support.evidence_status == (
            "unavailable"
        )

        assert graph.support.denominator == 0

    if profile == "uncorrelated":

        for capability in (
            Capability.PROCESSING_DURATION,
            Capability.QUEUE_WAITING_TIME,
        ):

            analytical = result.outcome_for(
                capability
            ).result

            assert analytical.support.denominator is None

    if profile == "missing_resource_role":

        grouping = result.outcome_for(
            Capability.RESOURCE_GROUPING
        ).result

        assert grouping.identified_event_count == 5

        assert grouping.resources == ()

    serialized = result.model_dump_json()

    restored = MiningResult.model_validate_json(
        serialized
    )

    assert restored == result


# =========================================================
# SHARED ASSESSMENT AND CONTEXT PREPARATION
# =========================================================


def test_assessment_and_contexts_prepared_once(
    monkeypatch,
    ingestion,
):

    calls = {
        "assessment": 0,
        "projection": 0,
        "mining": 0,
        "temporal": 0,
    }

    def instrument(name, operation):

        def wrapped(*args, **kwargs):

            calls[name] += 1

            return operation(*args, **kwargs)

        return wrapped

    operations = {
        "assessment":
            "assess_quality_and_capabilities",

        "projection":
            "project_execution_capabilities",

        "mining":
            "prepare_mining_context",

        "temporal":
            "prepare_temporal_mining_context",
    }

    for name, attribute in operations.items():

        original = getattr(
            mining_service,
            attribute,
        )

        monkeypatch.setattr(
            mining_service,
            attribute,
            instrument(name, original),
        )

    output = run(ingestion)

    assert not output.mining_result.has_failures

    assert calls == {
        "assessment": 1,
        "projection": 1,
        "mining": 1,
        "temporal": 1,
    }


def test_occurrence_algorithms_share_resolved_evidence(
    ingestion,
):

    output = run(ingestion)

    result = output.mining_result

    processing = result.outcome_for(
        Capability.PROCESSING_DURATION
    ).result

    waiting = result.outcome_for(
        Capability.QUEUE_WAITING_TIME
    ).result

    processing_interval, = [
        interval
        for target in processing.activities
        for interval in target.evidence
    ]

    waiting_interval, = [
        interval
        for target in waiting.activities
        for interval in target.evidence
    ]

    assert processing_interval.occurrence == (
        waiting_interval.occurrence
    )

    inherited = (
        output.quality_assessment
        .temporal_assessment
        .eligible_processing_occurrences
    )

    assert processing_interval.occurrence in inherited


# =========================================================
# PRECONDITION FAILURES
# =========================================================


@pytest.mark.parametrize(
    "invalid",
    [None, {}, []],
)
def test_non_ingestion_input_rejected(invalid):

    with pytest.raises(
        TypeError,
        match="Expected an IngestionResult",
    ):

        run(invalid)


def test_rejected_ingestion_rejected(helpers):

    rejected = DFG["ingest_rows"](
        helpers,
        [],
    )

    assert not rejected.is_successful

    with pytest.raises(
        ValueError,
        match="requires successful ingestion",
    ):

        run(rejected)


def test_missing_mapping_context_rejected(ingestion):

    modified = ingestion.model_copy(
        update={"mapping_context": None}
    )

    with pytest.raises(
        ValueError,
        match="requires a verified mapping context",
    ):

        run(modified)


def test_inconsistent_log_fingerprint_rejected(
    ingestion,
):

    context = ingestion.mapping_context.model_copy(
        update={
            "canonical_log_sha256": "f" * 64,
        }
    )

    modified = ingestion.model_copy(
        update={"mapping_context": context}
    )

    with pytest.raises(ValueError):

        run(modified)


@pytest.mark.parametrize(
    "overrides",
    [
        {"capability_report_ref": ""},
        {"execution_capability_report_ref": ""},
        {"execution_capability_report_ref": ORIGINAL_REF},
    ],
)
def test_invalid_report_references_rejected(
    ingestion,
    overrides,
):

    with pytest.raises(ValueError):

        run(ingestion, **overrides)


# =========================================================
# FAILURE ISOLATION
# =========================================================


def replace_algorithm(
    monkeypatch,
    capability,
    replacement,
):

    for attribute in (
        "EVENT_ALGORITHMS",
        "OCCURRENCE_ALGORITHMS",
    ):

        registry = getattr(
            mining_service,
            attribute,
        )

        if capability not in registry:

            continue

        modified = dict(registry)

        modified[capability] = replacement

        monkeypatch.setattr(
            mining_service,
            attribute,
            MappingProxyType(modified),
        )

        return

    pytest.fail("Unknown synthetic test capability")


def assert_isolated_failure(
    result,
    capability,
    failure_code,
):

    failed = result.outcome_for(capability)

    assert failed.status == "failed"

    assert failed.failure_code == failure_code

    assert failed.result is None

    assert result.has_failures

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 7

    assert sum(
        item.status == "failed"
        for item in result.outcomes
    ) == 1

    assert sum(
        item.status == "skipped_not_implemented"
        for item in result.outcomes
    ) == 4


def test_real_pm4py_failure_is_isolated(
    monkeypatch,
    ingestion,
):

    def fail(frame):

        raise RuntimeError(
            "Confidential synthetic source value"
        )

    monkeypatch.setattr(
        pm4py_adapter.pm4py,
        "discover_dfg",
        fail,
    )

    output = run(ingestion)

    result = output.mining_result

    assert_isolated_failure(
        result,
        Capability.FREQUENCY_DFG,
        "execution_error",
    )

    assert result.outcome_for(
        Capability.PROCESS_VARIANTS
    ).is_completed

    assert "Confidential synthetic source value" not in (
        result.model_dump_json()
    )


def test_invalid_pm4py_result_is_isolated(
    monkeypatch,
    ingestion,
):

    monkeypatch.setattr(
        pm4py_adapter.pm4py,
        "get_variants",
        lambda frame: {"invalid-variant": 1},
    )

    output = run(ingestion)

    assert_isolated_failure(
        output.mining_result,
        Capability.PROCESS_VARIANTS,
        "invalid_analytical_result",
    )


@pytest.mark.parametrize(
    ("error_type", "expected_code"),
    [
        (MiningExecutionError, "execution_error"),
        (
            InvalidDiscoveryResultError,
            "invalid_analytical_result",
        ),
    ],
)
def test_occurrence_algorithm_failure_is_isolated(
    monkeypatch,
    ingestion,
    error_type,
    expected_code,
):

    def fail(context):

        raise error_type(
            "Synthetic occurrence execution failure"
        )

    replace_algorithm(
        monkeypatch,
        Capability.QUEUE_WAITING_TIME,
        fail,
    )

    result = run(ingestion).mining_result

    assert_isolated_failure(
        result,
        Capability.QUEUE_WAITING_TIME,
        expected_code,
    )

    assert result.outcome_for(
        Capability.PROCESSING_DURATION
    ).is_completed


def test_missing_analytical_result_is_isolated(
    monkeypatch,
    ingestion,
):

    replace_algorithm(
        monkeypatch,
        Capability.RESOURCE_GROUPING,
        lambda context: None,
    )

    result = run(ingestion).mining_result

    assert_isolated_failure(
        result,
        Capability.RESOURCE_GROUPING,
        "invalid_analytical_result",
    )


def test_wrong_analytical_result_type_is_isolated(
    monkeypatch,
    ingestion,
):

    original = mining_service.EVENT_ALGORITHMS[
        Capability.PROCESS_VARIANTS
    ]

    replace_algorithm(
        monkeypatch,
        Capability.FREQUENCY_DFG,
        original,
    )

    result = run(ingestion).mining_result

    assert_isolated_failure(
        result,
        Capability.FREQUENCY_DFG,
        "invalid_analytical_result",
    )


@pytest.mark.parametrize(
    "error_type",
    [MemoryError, RuntimeError, TypeError],
)
def test_unexpected_and_infrastructure_errors_propagate(
    monkeypatch,
    ingestion,
    error_type,
):

    def fail(context):

        raise error_type(
            "Unexpected synthetic failure"
        )

    replace_algorithm(
        monkeypatch,
        Capability.FREQUENCY_DFG,
        fail,
    )

    with pytest.raises(error_type):

        run(ingestion)


def test_assessment_failure_prevents_all_dispatch(
    monkeypatch,
    ingestion,
):

    calls = []

    def fail_assessment(*args, **kwargs):

        raise ValueError(
            "Synthetic assessment failure"
        )

    def unexpected_algorithm(context):

        calls.append(context)

        pytest.fail(
            "Dispatch must not start after assessment failure"
        )

    monkeypatch.setattr(
        mining_service,
        "assess_quality_and_capabilities",
        fail_assessment,
    )

    for capability in tuple(
        mining_service.EVENT_ALGORITHMS
    ):

        replace_algorithm(
            monkeypatch,
            capability,
            unexpected_algorithm,
        )

    with pytest.raises(
        ValueError,
        match="Synthetic assessment failure",
    ):

        run(ingestion)

    assert not calls


# =========================================================
# REPRODUCIBILITY AND CONSERVATION
# =========================================================


def test_service_preserves_ingestion_and_assessment(
    ingestion,
):

    before = ingestion.model_dump_json()

    first = run(ingestion)

    second = run(ingestion)

    assert first == second

    assert ingestion.model_dump_json() == before

    assert first.mining_result.model_dump_json() == (
        second.mining_result.model_dump_json()
    )

    assert all(
        item.implementation_status == "not_implemented"
        for item
        in first.quality_assessment.capability_report.assessments
    )

    assert all(
        item.provenance.capability_report_ref == (
            EXECUTION_REF
        )
        for outcome in first.mining_result.outcomes
        if outcome.is_completed
        for item in (outcome.result,)
    )

    with pytest.raises(FrozenInstanceError):

        first.mining_result = None
