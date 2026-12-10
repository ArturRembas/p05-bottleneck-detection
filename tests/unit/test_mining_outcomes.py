"""Analytical execution outcome tests for WP-M2-05."""

import runpy

from pathlib import Path

import pytest

from pydantic import ValidationError

from core.models.capabilities import Capability

from core.models.mining import (
    CaseSpanResult,
    FrequencyDFG,
    InterEventGapsResult,
    ObservedRepetitionsResult,
    OccurrencePerformanceResult,
    ProcessVariantsResult,
    ResourceGroupingResult,
)

from core.models.mining_outcomes import (
    AnalysisExecutionStatus,
    AnalysisFailureCode,
    AnalysisOutcome,
)


HERE = Path(__file__).parent

STRUCTURAL = runpy.run_path(
    str(HERE / "test_structural_mining_models.py")
)

PERFORMANCE = runpy.run_path(
    str(HERE / "test_performance_result_models.py")
)

RESOURCE = runpy.run_path(
    str(HERE / "test_resource_grouping_models.py")
)


def result_payload(capability):

    if capability == "frequency_dfg":

        return STRUCTURAL["graph_payload"]()

    if capability == "process_variants":

        return STRUCTURAL["variants_payload"]()

    if capability == "observed_repetitions":

        return STRUCTURAL["repetitions_payload"]()

    if capability == "inter_event_gaps":

        return PERFORMANCE["gaps_payload"]()

    if capability == "observed_case_span":

        return PERFORMANCE["spans_payload"]()

    if capability == "resource_grouping":

        return RESOURCE["grouping_payload"]()

    if capability in (
        "queue_waiting_time",
        "processing_duration",
    ):

        payload = PERFORMANCE[
            "occurrence_result_payload"
        ]()

        if capability == "processing_duration":

            payload["metric"] = capability

            payload["provenance"]["algorithm_id"] = (
                "processing-duration"
            )

            for activity in payload["activities"]:

                activity["metric"] = capability

                for interval in activity["evidence"]:

                    interval["metric"] = capability

                if activity["evidence"]:

                    activity["statistics"] = PERFORMANCE[
                        "stats"
                    ]([900_000_000])

        return payload

    raise ValueError("No synthetic result fixture")


def completed_payload(capability="frequency_dfg", result=None):

    if result is None:

        result = result_payload(capability)

    support = result["support"]

    return {
        "assessment": {
            "capability": capability,
            "evidence_status": support["evidence_status"],
            "implementation_status": "implemented",
            "scope": "Synthetic analytical scope.",
            "rationale": "Synthetic test evidence.",
            "limitations": support["limitations"],
            "coverage": support["coverage"],
        },
        "status": "completed",
        "result": result,
        "failure_code": None,
    }


def unavailable_assessment(
    capability="queue_length",
    implemented=False,
):

    return {
        "capability": capability,
        "evidence_status": "unavailable",
        "implementation_status": (
            "implemented"
            if implemented
            else "not_implemented"
        ),
        "scope": "Synthetic analytical scope.",
        "rationale": "Required evidence unavailable.",
        "limitations": (
            "Insufficient analytical evidence.",
        ),
        "coverage": None,
    }


# =========================================================
# EXECUTION STATUS INVENTORY
# =========================================================


def test_execution_status_inventory():

    assert {
        item.value for item in AnalysisExecutionStatus
    } == {
        "completed",
        "skipped_unavailable_evidence",
        "skipped_not_implemented",
        "failed",
    }


def test_failure_code_inventory():

    assert {
        item.value for item in AnalysisFailureCode
    } == {
        "execution_error",
        "invalid_analytical_result",
    }


# =========================================================
# COMPLETED ANALYTICAL RESULTS
# =========================================================


@pytest.mark.parametrize(
    ("capability", "expected_type"),
    [
        ("frequency_dfg", FrequencyDFG),
        ("process_variants", ProcessVariantsResult),
        ("observed_repetitions", ObservedRepetitionsResult),
        ("inter_event_gaps", InterEventGapsResult),
        ("observed_case_span", CaseSpanResult),
        ("processing_duration", OccurrencePerformanceResult),
        ("queue_waiting_time", OccurrencePerformanceResult),
        ("resource_grouping", ResourceGroupingResult),
    ],
)
def test_completed_result_matches_capability(
    capability,
    expected_type,
):

    result = AnalysisOutcome.model_validate(
        completed_payload(capability)
    )

    assert result.capability == Capability(capability)

    assert result.is_completed

    assert type(result.result) is expected_type

    assert result.failure_code is None

    assert (
        result.result.support.coverage
        == result.assessment.coverage
    )


def test_completed_result_requires_implementation():

    payload = completed_payload()

    payload["assessment"]["implementation_status"] = (
        "not_implemented"
    )

    with pytest.raises(
        ValidationError,
        match="requires an implemented capability",
    ):

        AnalysisOutcome.model_validate(payload)


def test_completed_execution_requires_result():

    payload = completed_payload()

    payload["result"] = None

    with pytest.raises(
        ValidationError,
        match="requires an analytical result",
    ):

        AnalysisOutcome.model_validate(payload)


def test_result_type_must_match_capability():

    payload = completed_payload()

    payload["assessment"]["capability"] = "inter_event_gaps"

    with pytest.raises(
        ValidationError,
        match="Result type does not match",
    ):

        AnalysisOutcome.model_validate(payload)


def test_occurrence_metric_must_match_capability():

    payload = completed_payload("queue_waiting_time")

    payload["assessment"]["capability"] = "processing_duration"

    with pytest.raises(
        ValidationError,
        match="Occurrence metric does not match",
    ):

        AnalysisOutcome.model_validate(payload)


@pytest.mark.parametrize(
    "capability",
    [
        "waiting_time_dynamics",
        "queue_length",
        "resource_utilization",
        "capacity_bottleneck_assessment",
    ],
)
def test_advanced_capability_has_no_supported_result(
    capability,
):

    payload = completed_payload()

    payload["assessment"]["capability"] = capability

    with pytest.raises(
        ValidationError,
        match="Result type does not match",
    ):

        AnalysisOutcome.model_validate(payload)


# =========================================================
# COMPLETED DESCRIPTIVE INVENTORIES
# =========================================================


def unavailable_result_payload(capability):

    result = result_payload(capability)

    if capability in (
        "frequency_dfg",
        "inter_event_gaps",
    ):

        result["event_count"] = 2

        result["case_count"] = 2

        result["transitions"] = []

        result["support"] = PERFORMANCE["support"](
            "adjacent_pair", 0, 0, 0, "unavailable"
        )

        if capability == "frequency_dfg":

            activities = [
                {"activity": "A", "count": 1},
                {"activity": "B", "count": 1},
            ]

            result["activities"] = activities

            result["start_activities"] = activities

            result["end_activities"] = activities

    elif capability == "queue_waiting_time":

        result["support"] = PERFORMANCE["support"](
            "occurrence", 0, 2, 0, "unavailable"
        )

        for activity in result["activities"]:

            activity["support"] = PERFORMANCE["support"](
                "occurrence", 0, 1, 0, "unavailable"
            )

            activity["evidence"] = []

            activity["statistics"] = None

    elif capability == "resource_grouping":

        result["resource_role"] = None

        result["resources"] = []

        result["support"] = RESOURCE["support"](
            0, 5, 0, "unavailable"
        )

    else:

        raise ValueError("Unsupported empty fixture")

    return result


@pytest.mark.parametrize(
    "capability",
    [
        "frequency_dfg",
        "inter_event_gaps",
        "queue_waiting_time",
        "resource_grouping",
    ],
)
def test_completed_inventory_can_have_unavailable_evidence(
    capability,
):

    result = AnalysisOutcome.model_validate(
        completed_payload(
            capability,
            unavailable_result_payload(capability),
        )
    )

    assert result.is_completed

    assert result.result is not None

    assert result.assessment.evidence_status == (
        "unavailable"
    )

    assert result.result.support.eligible_count == 0

    assert result.failure_code is None


def test_empty_repetition_inventory_is_not_execution_failure():

    payload = result_payload("observed_repetitions")

    payload["repetitions"] = []

    result = AnalysisOutcome.model_validate(
        completed_payload(
            "observed_repetitions",
            payload,
        )
    )

    assert result.is_completed

    assert result.result.total_repetition_count == 0

    assert result.assessment.evidence_status == "partial"


# =========================================================
# SKIPPED EXECUTIONS
# =========================================================


@pytest.mark.parametrize(
    "capability",
    [item.value for item in Capability],
)
def test_not_implemented_capability_can_be_skipped(capability):

    result = AnalysisOutcome(
        assessment=unavailable_assessment(capability),
        status="skipped_not_implemented",
    )

    assert result.capability == Capability(capability)

    assert not result.is_completed

    assert result.result is None

    assert result.failure_code is None


@pytest.mark.parametrize(
    "capability",
    [
        "frequency_dfg",
        "observed_repetitions",
    ],
)
def test_evidence_can_exist_for_unimplemented_algorithm(
    capability,
):

    payload = completed_payload(capability)

    payload["assessment"]["implementation_status"] = (
        "not_implemented"
    )

    payload["status"] = "skipped_not_implemented"

    payload["result"] = None

    result = AnalysisOutcome.model_validate(payload)

    assert not result.is_completed

    assert result.assessment.evidence_status in (
        "available",
        "partial",
    )


def test_implemented_capability_cannot_be_skipped_as_unimplemented():

    payload = completed_payload()

    payload["status"] = "skipped_not_implemented"

    payload["result"] = None

    with pytest.raises(
        ValidationError,
        match="cannot be skipped as not implemented",
    ):

        AnalysisOutcome.model_validate(payload)


def test_unavailable_evidence_can_prevent_execution():

    result = AnalysisOutcome(
        assessment=unavailable_assessment(
            "queue_waiting_time",
            implemented=True,
        ),
        status="skipped_unavailable_evidence",
    )

    assert not result.is_completed

    assert result.result is None


@pytest.mark.parametrize(
    "capability",
    [
        "frequency_dfg",
        "queue_waiting_time",
    ],
)
def test_available_or_partial_evidence_cannot_use_unavailable_skip(
    capability,
):

    payload = completed_payload(capability)

    payload["status"] = "skipped_unavailable_evidence"

    payload["result"] = None

    with pytest.raises(
        ValidationError,
        match="requires unavailable evidence",
    ):

        AnalysisOutcome.model_validate(payload)


def test_unimplemented_capability_requires_correct_skip_reason():

    with pytest.raises(
        ValidationError,
        match="requires an implemented capability",
    ):

        AnalysisOutcome(
            assessment=unavailable_assessment(),
            status="skipped_unavailable_evidence",
        )


@pytest.mark.parametrize(
    "status",
    [
        "skipped_not_implemented",
        "skipped_unavailable_evidence",
        "failed",
    ],
)
def test_noncompleted_execution_cannot_contain_result(status):

    payload = completed_payload()

    payload["status"] = status

    if status == "failed":

        payload["failure_code"] = "execution_error"

    with pytest.raises(
        ValidationError,
        match="cannot contain a result",
    ):

        AnalysisOutcome.model_validate(payload)


# =========================================================
# ANALYTICAL FAILURES
# =========================================================


@pytest.mark.parametrize(
    "failure_code",
    [
        "execution_error",
        "invalid_analytical_result",
    ],
)
def test_failed_execution_preserves_evidence_status(
    failure_code,
):

    payload = completed_payload()

    payload.update({
        "status": "failed",
        "result": None,
        "failure_code": failure_code,
    })

    result = AnalysisOutcome.model_validate(payload)

    assert result.assessment.evidence_status == "available"

    assert result.failure_code == failure_code

    assert not result.is_completed

    assert result.result is None


def test_failed_execution_requires_failure_code():

    payload = completed_payload()

    payload.update({
        "status": "failed",
        "result": None,
    })

    with pytest.raises(
        ValidationError,
        match="requires a failure code",
    ):

        AnalysisOutcome.model_validate(payload)


def test_unimplemented_algorithm_cannot_report_execution_failure():

    with pytest.raises(
        ValidationError,
        match="requires an implemented capability",
    ):

        AnalysisOutcome(
            assessment=unavailable_assessment(),
            status="failed",
            failure_code="execution_error",
        )


@pytest.mark.parametrize(
    "status",
    [
        "completed",
        "skipped_not_implemented",
        "skipped_unavailable_evidence",
    ],
)
def test_failure_code_only_allowed_for_failed_execution(status):

    payload = completed_payload()

    payload["status"] = status

    payload["failure_code"] = "execution_error"

    if status != "completed":

        payload["result"] = None

    with pytest.raises(
        ValidationError,
        match="Only failed execution",
    ):

        AnalysisOutcome.model_validate(payload)


def test_arbitrary_exception_message_is_not_a_failure_code():

    payload = completed_payload()

    payload.update({
        "status": "failed",
        "result": None,
        "failure_code": "Unexpected raw exception contents",
    })

    with pytest.raises(ValidationError):

        AnalysisOutcome.model_validate(payload)


def test_outcome_rejects_raw_exception_field():

    payload = completed_payload()

    payload["exception_message"] = "Confidential source values"

    with pytest.raises(ValidationError):

        AnalysisOutcome.model_validate(payload)


# =========================================================
# CAPABILITY AND RESULT CONSISTENCY
# =========================================================


def test_result_must_preserve_evidence_status():

    payload = completed_payload()

    payload["assessment"]["evidence_status"] = "partial"

    payload["assessment"]["limitations"] = (
        "Ordering ambiguity.",
    )

    with pytest.raises(
        ValidationError,
        match="evidence status differs",
    ):

        AnalysisOutcome.model_validate(payload)


def test_result_must_preserve_assessed_coverage():

    payload = completed_payload("resource_grouping")

    payload["assessment"]["coverage"] = {
        "unit": "event",
        "eligible_count": 3,
        "denominator": 5,
    }

    with pytest.raises(
        ValidationError,
        match="coverage differs",
    ):

        AnalysisOutcome.model_validate(payload)


def test_result_must_preserve_assessment_limitations():

    payload = completed_payload("observed_repetitions")

    payload["assessment"]["limitations"] = (
        "An additional ordering restriction.",
    )

    with pytest.raises(
        ValidationError,
        match="does not preserve assessment limitations",
    ):

        AnalysisOutcome.model_validate(payload)


def test_result_may_add_specific_limitations():

    payload = completed_payload("observed_repetitions")

    original = payload["result"]["support"]["limitations"]

    payload["result"]["support"]["limitations"] = (
        *original,
        "Additional result-specific limitation.",
    )

    result = AnalysisOutcome.model_validate(payload)

    assert len(result.result.support.limitations) == (
        len(original) + 1
    )


# =========================================================
# SERIALIZATION AND IMMUTABILITY
# =========================================================


@pytest.mark.parametrize(
    "capability",
    [
        "frequency_dfg",
        "process_variants",
        "observed_repetitions",
        "inter_event_gaps",
        "observed_case_span",
        "processing_duration",
        "queue_waiting_time",
        "resource_grouping",
    ],
)
def test_completed_outcome_round_trip(capability):

    result = AnalysisOutcome.model_validate(
        completed_payload(capability)
    )

    serialized = result.model_dump_json()

    restored = AnalysisOutcome.model_validate_json(
        serialized
    )

    assert restored == result

    assert type(restored.result) is type(result.result)

    assert restored.model_dump_json() == serialized

    with pytest.raises(ValidationError):

        result.status = "failed"


@pytest.mark.parametrize(
    ("status", "implemented", "failure_code"),
    [
        ("skipped_not_implemented", False, None),
        ("skipped_unavailable_evidence", True, None),
        ("failed", True, "execution_error"),
    ],
)
def test_noncompleted_outcome_round_trip(
    status,
    implemented,
    failure_code,
):

    result = AnalysisOutcome(
        assessment=unavailable_assessment(
            "queue_waiting_time",
            implemented=implemented,
        ),
        status=status,
        failure_code=failure_code,
    )

    serialized = result.model_dump_json()

    restored = AnalysisOutcome.model_validate_json(
        serialized
    )

    assert restored == result

    assert restored.result is None

    assert restored.model_dump_json() == serialized
