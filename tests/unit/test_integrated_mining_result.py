"""Integrated mining result consistency tests."""

from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pydantic import ValidationError

from core.models.capabilities import Capability

from core.models.mining_result import MiningResult


HERE = Path(__file__).parent

OUTCOMES = runpy.run_path(
    str(HERE / "test_mining_outcomes.py")
)

STRUCTURAL = OUTCOMES["STRUCTURAL"]

PERFORMANCE = OUTCOMES["PERFORMANCE"]

RESOURCE = OUTCOMES["RESOURCE"]

TEMPORAL = PERFORMANCE["TEMPORAL"]

T0 = "2026-10-01T09:00:00Z"

T1 = "2026-10-01T09:15:00Z"

T2 = "2026-10-01T09:30:00Z"

EXECUTION_REF = "capability-execution-001"

ORIGINAL_REF = "capability-original-001"


def support(
    unit, eligible, denominator, cases,
    status="available",
):

    return PERFORMANCE["support"](
        unit,
        eligible,
        denominator,
        cases,
        status,
    )


def stats(values):

    return PERFORMANCE["stats"](values)


def gap(case, source, target, i, j, first, last):

    return {
        "case_id": case,
        "source_activity": source,
        "target_activity": target,
        "source_event_index": i,
        "target_event_index": j,
        "source_timestamp": first,
        "target_timestamp": last,
    }


def gaps_payload():

    return {
        "provenance": PERFORMANCE["provenance"](
            "inter-event-gaps"
        ),
        "event_count": 6,
        "case_count": 3,
        "support": support(
            "adjacent_pair", 3, 3, 2
        ),
        "transitions": [
            {
                "source_activity": "A",
                "target_activity": "B",
                "support": support(
                    "adjacent_pair", 2, 2, 2
                ),
                "statistics": stats([
                    900_000_000,
                    900_000_000,
                ]),
                "evidence": [
                    gap("0001", "A", "B", 0, 1, T0, T1),
                    gap("0002", "A", "B", 3, 4, T0, T1),
                ],
            },
            {
                "source_activity": "B",
                "target_activity": "A",
                "support": support(
                    "adjacent_pair", 1, 1, 1
                ),
                "statistics": stats([900_000_000]),
                "evidence": [
                    gap("0001", "B", "A", 1, 2, T1, T2),
                ],
            },
        ],
    }


def spans_payload():

    return {
        "provenance": PERFORMANCE["provenance"](
            "observed-case-span"
        ),
        "event_count": 6,
        "case_count": 3,
        "support": support("case", 3, 3, 3),
        "statistics": stats([
            1_800_000_000,
            900_000_000,
            0,
        ]),
        "spans": [
            {
                "case_id": case,
                "event_count": count,
                "first_event_index": first_index,
                "last_event_index": last_index,
                "first_timestamp": T0,
                "last_timestamp": last_time,
            }
            for case, count, first_index, last_index, last_time
            in (
                ("0001", 3, 0, 2, T2),
                ("0002", 2, 3, 4, T1),
                ("0003", 1, 5, 5, T0),
            )
        ],
    }


def occurrence():

    endpoint = TEMPORAL["endpoint"]

    return {
        "case_id": "0001",
        "activity": "A",
        "activity_instance_id": "A001",
        "source_event_indices": [0],
        "queue_entry": endpoint(
            0,
            "queue_entry",
            "2026-10-01T08:50:00Z",
        ),
        "start": endpoint(
            0,
            "start_timestamp",
            "2026-10-01T08:55:00Z",
        ),
        "completion": endpoint(
            0,
            "timestamp",
            T0,
        ),
        "association_ambiguities": (),
    }


def occurrence_performance(metric):

    activities = []

    for activity, candidates in (
        ("A", 3),
        ("B", 2),
        ("C", 1),
    ):

        eligible = int(activity == "A")

        activities.append({
            "activity": activity,
            "metric": metric,
            "candidate_occurrence_count": candidates,
            "support": support(
                "occurrence",
                eligible,
                candidates,
                eligible,
                "partial" if eligible else "unavailable",
            ),
            "statistics": (
                stats([300_000_000])
                if eligible else None
            ),
            "evidence": (
                [{
                    "metric": metric,
                    "occurrence": occurrence(),
                }]
                if eligible else []
            ),
        })

    return {
        "provenance": PERFORMANCE["provenance"](
            metric.replace("_", "-"),
            "resolved_occurrence",
        ),
        "metric": metric,
        "event_count": 6,
        "case_count": 3,
        "candidate_occurrence_count": 6,
        "support": support(
            "occurrence", 1, 6, 1, "partial"
        ),
        "activities": activities,
    }


def resource_payload():

    payload = RESOURCE["grouping_payload"]()

    payload["event_count"] = 6

    payload["support"] = RESOURCE["support"](
        4, 6, 2
    )

    payload["resources"][0]["observations"] = [
        RESOURCE["observation"](0, "0001"),
        RESOURCE["observation"](1, "0001"),
    ]

    payload["resources"][1]["observations"] = [
        RESOURCE["observation"](3, "0002"),
        RESOURCE["observation"](4, "0002"),
    ]

    return payload


def analytical_results():

    return {
        "frequency_dfg": STRUCTURAL["graph_payload"](),
        "process_variants": STRUCTURAL["variants_payload"](),
        "observed_repetitions": (
            STRUCTURAL["repetitions_payload"]()
        ),
        "inter_event_gaps": gaps_payload(),
        "observed_case_span": spans_payload(),
        "processing_duration": occurrence_performance(
            "processing_duration"
        ),
        "queue_waiting_time": occurrence_performance(
            "queue_waiting_time"
        ),
        "resource_grouping": resource_payload(),
    }


def integrated_payload(results=None):

    if results is None:

        results = analytical_results()

    outcomes = []

    for capability in Capability:

        name = capability.value

        if name in results:

            result = deepcopy(results[name])

            result["provenance"][
                "capability_report_ref"
            ] = EXECUTION_REF

            outcomes.append(
                OUTCOMES["completed_payload"](
                    name, result
                )
            )

        else:

            outcomes.append({
                "assessment": OUTCOMES[
                    "unavailable_assessment"
                ](name),
                "status": "skipped_not_implemented",
                "result": None,
                "failure_code": None,
            })

    execution_assessments = [
        deepcopy(item["assessment"])
        for item in outcomes
    ]

    original_assessments = deepcopy(
        execution_assessments
    )

    for item in original_assessments:

        item["implementation_status"] = (
            "not_implemented"
        )

    provenance = STRUCTURAL["provenance"](
        "frequency-dfg"
    )

    return {
        "original_capability_report": {
            "capability_report_ref": ORIGINAL_REF,
            "provenance": deepcopy(
                provenance["quality_provenance"]
            ),
            "assessments": original_assessments,
        },
        "execution_capability_report": {
            "capability_report_ref": EXECUTION_REF,
            "provenance": deepcopy(
                provenance["quality_provenance"]
            ),
            "assessments": execution_assessments,
        },
        "canonical_log_sha256": (
            provenance["canonical_log_sha256"]
        ),
        "mapping_revision_fingerprint": (
            provenance["mapping_revision_fingerprint"]
        ),
        "event_count": 6,
        "case_count": 3,
        "outcomes": outcomes,
    }


def outcome(payload, capability):

    return next(
        item
        for item in payload["outcomes"]
        if item["assessment"]["capability"] == capability
    )


def fail(payload, capability):

    outcome(payload, capability).update({
        "status": "failed",
        "result": None,
        "failure_code": "execution_error",
    })


# =========================================================
# VALID INTEGRATED RESULT
# =========================================================


def test_complete_integrated_mining_result():

    result = MiningResult.model_validate(
        integrated_payload()
    )

    assert result.event_count == 6

    assert result.case_count == 3

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed for item in result.outcomes
    ) == 8

    assert not result.has_failures

    assert result.outcome_for(
        Capability.FREQUENCY_DFG
    ).result.adjacent_pair_count == 3

    assert result.outcome_for(
        Capability.OBSERVED_CASE_SPAN
    ).result.statistics.mean_seconds == 900

    assert result.outcome_for(
        Capability.QUEUE_WAITING_TIME
    ).result.support.eligible_count == 1

    assert result.outcome_for(
        Capability.RESOURCE_GROUPING
    ).result.support.coverage_ratio == pytest.approx(
        4 / 6
    )


def test_one_failed_analysis_preserves_other_results():

    payload = integrated_payload()

    fail(payload, "frequency_dfg")

    result = MiningResult.model_validate(payload)

    assert result.has_failures

    assert result.outcome_for(
        Capability.FREQUENCY_DFG
    ).result is None

    assert result.outcome_for(
        Capability.PROCESS_VARIANTS
    ).is_completed

    assert result.outcome_for(
        Capability.QUEUE_WAITING_TIME
    ).is_completed


def test_all_implemented_analyses_may_fail_explicitly():

    payload = integrated_payload()

    for item in payload["outcomes"]:

        if item["status"] == "completed":

            item.update({
                "status": "failed",
                "result": None,
                "failure_code": "execution_error",
            })

    result = MiningResult.model_validate(payload)

    assert result.has_failures

    assert not any(
        item.is_completed for item in result.outcomes
    )


def test_all_algorithms_can_be_not_implemented():

    result = MiningResult.model_validate(
        integrated_payload({})
    )

    assert not result.has_failures

    assert all(
        item.status == "skipped_not_implemented"
        for item in result.outcomes
    )


def test_integrated_result_round_trip():

    result = MiningResult.model_validate(
        integrated_payload()
    )

    serialized = result.model_dump_json()

    restored = MiningResult.model_validate_json(
        serialized
    )

    assert restored == result

    assert restored.model_dump_json() == serialized

    with pytest.raises(ValidationError):

        result.event_count = 7


# =========================================================
# CAPABILITY REPORT AND PROVENANCE
# =========================================================


def test_execution_report_requires_distinct_reference():

    payload = integrated_payload()

    payload["original_capability_report"][
        "capability_report_ref"
    ] = EXECUTION_REF

    with pytest.raises(
        ValidationError,
        match="requires a distinct reference",
    ):

        MiningResult.model_validate(payload)


def test_report_provenance_cannot_change():

    payload = integrated_payload()

    payload["original_capability_report"]["provenance"][
        "input_sha256"
    ] = "d" * 64

    with pytest.raises(
        ValidationError,
        match="Capability report provenance differs",
    ):

        MiningResult.model_validate(payload)


def test_projection_cannot_change_evidence_rationale():

    payload = integrated_payload()

    payload["original_capability_report"][
        "assessments"
    ][0]["rationale"] = "Different evidence rationale."

    with pytest.raises(
        ValidationError,
        match="changed evidence assessment",
    ):

        MiningResult.model_validate(payload)


def test_projection_cannot_downgrade_implementation():

    payload = integrated_payload({})

    payload["original_capability_report"][
        "assessments"
    ][0]["implementation_status"] = "implemented"

    with pytest.raises(
        ValidationError,
        match="cannot downgrade capability",
    ):

        MiningResult.model_validate(payload)


def test_outcome_assessment_must_match_execution_report():

    payload = integrated_payload()

    outcome(payload, "frequency_dfg")[
        "assessment"
    ]["scope"] = "Different execution scope."

    with pytest.raises(
        ValidationError,
        match="Outcome assessment differs",
    ):

        MiningResult.model_validate(payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("canonical_log_sha256", "d" * 64),
        ("mapping_revision_fingerprint", "e" * 64),
        ("capability_report_ref", ORIGINAL_REF),
    ],
)
def test_result_provenance_must_match_header(
    field, value,
):

    payload = integrated_payload()

    outcome(payload, "frequency_dfg")[
        "result"
    ]["provenance"][field] = value

    with pytest.raises(
        ValidationError,
        match="Analytical result provenance differs",
    ):

        MiningResult.model_validate(payload)


def test_quality_provenance_must_match_header():

    payload = integrated_payload()

    outcome(payload, "frequency_dfg")[
        "result"
    ]["provenance"]["quality_provenance"][
        "mapping_id"
    ] = "other-mapping"

    with pytest.raises(
        ValidationError,
        match="Analytical result provenance differs",
    ):

        MiningResult.model_validate(payload)


def test_all_results_require_common_population():

    payload = integrated_payload()

    payload["event_count"] = 7

    with pytest.raises(
        ValidationError,
        match="Analytical result population differs",
    ):

        MiningResult.model_validate(payload)


def test_invalid_integrated_population():

    payload = integrated_payload()

    payload["case_count"] = 7

    with pytest.raises(
        ValidationError,
        match="Case count exceeds event count",
    ):

        MiningResult.model_validate(payload)


def test_duplicate_analytical_outcome_rejected():

    payload = integrated_payload()

    payload["outcomes"].append(
        deepcopy(payload["outcomes"][0])
    )

    with pytest.raises(
        ValidationError,
        match="Duplicate analytical outcome",
    ):

        MiningResult.model_validate(payload)


def test_missing_analytical_outcome_rejected():

    payload = integrated_payload()

    payload["outcomes"].pop()

    with pytest.raises(
        ValidationError,
        match="Incomplete analytical outcome inventory",
    ):

        MiningResult.model_validate(payload)


# =========================================================
# CROSS-RESULT STRUCTURAL CONSISTENCY
# =========================================================
















# =========================================================
# CROSS-RESULT TEMPORAL CONSISTENCY
# =========================================================




















# =========================================================
# CROSS-RESULT SOURCE REFERENCES
# =========================================================


































# =========================================================
# CROSS-RESULT STRUCTURAL CONSISTENCY
# =========================================================
















# =========================================================
# CROSS-RESULT TEMPORAL CONSISTENCY
# =========================================================




















# =========================================================
# CROSS-RESULT SOURCE REFERENCES
# =========================================================










# =========================================================
# CROSS-RESULT STRUCTURAL CONSISTENCY
# =========================================================


def swap_graph_labels(graph):

    labels = {"A": "B", "B": "A", "C": "C"}

    for field in (
        "activities",
        "start_activities",
        "end_activities",
    ):

        for item in graph[field]:

            item["activity"] = labels[item["activity"]]

    for edge in graph["transitions"]:

        edge["source_activity"] = labels[
            edge["source_activity"]
        ]

        edge["target_activity"] = labels[
            edge["target_activity"]
        ]


def test_individually_valid_graph_can_disagree_with_variants():

    results = analytical_results()

    swap_graph_labels(results["frequency_dfg"])

    payload = integrated_payload(results)

    with pytest.raises(
        ValidationError,
        match="DFG is inconsistent with process variants",
    ):

        MiningResult.model_validate(payload)


def test_graph_and_gaps_checked_without_variants():

    results = analytical_results()

    swap_graph_labels(results["frequency_dfg"])

    payload = integrated_payload(results)

    fail(payload, "process_variants")

    with pytest.raises(
        ValidationError,
        match="inconsistent with adjacent gap frequencies",
    ):

        MiningResult.model_validate(payload)


def test_gap_cases_must_match_variant_cases():

    results = analytical_results()

    for target in results["inter_event_gaps"]["transitions"]:

        for item in target["evidence"]:

            if item["case_id"] == "0001":

                item["case_id"] = "9999"

    with pytest.raises(
        ValidationError,
        match="Gap case inventory differs from process variants",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def test_gap_activity_sequence_must_match_variant():

    results = analytical_results()

    # Keep the same aggregate frequencies, but exchange
    # the long and short case identities.

    variants = results["process_variants"]["variants"]

    variants[0]["case_ids"] = ["0002"]

    variants[1]["case_ids"] = ["0001"]

    payload = integrated_payload(results)

    fail(payload, "observed_repetitions")

    fail(payload, "observed_case_span")

    with pytest.raises(
        ValidationError,
        match="Gap sequence differs from process variant",
    ):

        MiningResult.model_validate(payload)


def test_repetition_inventory_must_match_variants():

    results = analytical_results()

    results["observed_repetitions"]["repetitions"] = []

    with pytest.raises(
        ValidationError,
        match="Repetition frequencies differ",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def test_repetition_indices_must_match_gap_evidence():

    results = analytical_results()

    results["observed_repetitions"]["repetitions"][0][
        "source_event_indices"
    ] = [0, 1]

    with pytest.raises(
        ValidationError,
        match="Repetition references differ",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


# =========================================================
# CROSS-RESULT TEMPORAL CONSISTENCY
# =========================================================


def test_span_populations_must_match_variants():

    results = analytical_results()

    spans = results["observed_case_span"]["spans"]

    spans[0]["event_count"] = 2

    spans[1]["event_count"] = 3

    with pytest.raises(
        ValidationError,
        match="Case span populations differ",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def test_span_duration_must_match_gap_sum():

    results = analytical_results()

    spans = results["observed_case_span"]

    spans["spans"][0]["last_timestamp"] = (
        "2026-10-01T09:30:01Z"
    )

    spans["statistics"] = stats([
        1_801_000_000,
        900_000_000,
        0,
    ])

    with pytest.raises(
        ValidationError,
        match="Case span differs from adjacent gap evidence",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def test_gap_case_inventory_must_match_span_cases():

    results = analytical_results()

    results["observed_case_span"]["spans"][0][
        "case_id"
    ] = "9999"

    payload = integrated_payload(results)

    fail(payload, "process_variants")

    with pytest.raises(
        ValidationError,
        match="Gap case inventory differs from case spans",
    ):

        MiningResult.model_validate(payload)


def test_occurrence_target_populations_must_match():

    results = analytical_results()

    waiting = results["queue_waiting_time"]

    waiting["activities"][0][
        "candidate_occurrence_count"
    ] = 2

    waiting["activities"][0]["support"] = support(
        "occurrence", 1, 2, 1, "partial"
    )

    waiting["activities"][1][
        "candidate_occurrence_count"
    ] = 3

    waiting["activities"][1]["support"] = support(
        "occurrence", 0, 3, 0, "unavailable"
    )

    with pytest.raises(
        ValidationError,
        match="activity populations differ",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def test_shared_occurrence_evidence_must_match():

    results = analytical_results()

    evidence = results["processing_duration"][
        "activities"
    ][0]["evidence"][0]["occurrence"]

    # Queue entry does not affect the processing duration.
    # The individual processing result remains valid.

    evidence["queue_entry"]["observations"][0][
        "timestamp"
    ] = "2026-10-01T08:49:00Z"

    with pytest.raises(
        ValidationError,
        match="occurrence evidence differs",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def remove_eligible_occurrence(result):

    activity = result["activities"][0]

    activity["support"] = support(
        "occurrence", 0, 3, 0, "unavailable"
    )

    activity["evidence"] = []

    activity["statistics"] = None

    result["support"] = support(
        "occurrence", 0, 6, 0, "unavailable"
    )


@pytest.mark.parametrize(
    ("metric", "message"),
    [
        (
            "queue_waiting_time",
            "Eligible waiting interval omitted",
        ),
        (
            "processing_duration",
            "Eligible processing interval omitted",
        ),
    ],
)
def test_eligible_counterpart_cannot_be_omitted(
    metric, message,
):

    results = analytical_results()

    remove_eligible_occurrence(results[metric])

    with pytest.raises(
        ValidationError,
        match=message,
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def test_pair_local_eligibility_remains_independent():

    results = analytical_results()

    evidence = results["processing_duration"][
        "activities"
    ][0]["evidence"][0]["occurrence"]

    evidence["queue_entry"] = {
        "status": "missing",
        "observations": [],
    }

    remove_eligible_occurrence(
        results["queue_waiting_time"]
    )

    result = MiningResult.model_validate(
        integrated_payload(results)
    )

    assert result.outcome_for(
        Capability.PROCESSING_DURATION
    ).result.support.eligible_count == 1

    assert result.outcome_for(
        Capability.QUEUE_WAITING_TIME
    ).result.support.eligible_count == 0


def test_failed_waiting_does_not_invalidate_processing():

    payload = integrated_payload()

    fail(payload, "queue_waiting_time")

    result = MiningResult.model_validate(payload)

    assert result.has_failures

    assert result.outcome_for(
        Capability.PROCESSING_DURATION
    ).is_completed


# =========================================================
# CROSS-RESULT SOURCE REFERENCES
# =========================================================


def test_resource_case_reference_must_match_gap_identity():

    results = analytical_results()

    observations = results["resource_grouping"][
        "resources"
    ][0]["observations"]

    observations[0]["case_id"] = "0002"

    with pytest.raises(
        ValidationError,
        match="Cross-result source observation identity differs",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def test_occurrence_completion_matches_canonical_timestamp():

    results = analytical_results()

    for metric in (
        "processing_duration",
        "queue_waiting_time",
    ):

        target = results[metric]["activities"][0]

        evidence = target["evidence"][0]["occurrence"]

        evidence["completion"]["observations"][0][
            "timestamp"
        ] = "2026-10-01T09:01:00Z"

        if metric == "processing_duration":

            target["statistics"] = stats([
                360_000_000
            ])

    with pytest.raises(
        ValidationError,
        match="Cross-result source observation identity differs",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def test_references_cannot_exceed_event_population():

    results = analytical_results()

    # Source index 0 has already been represented by
    # the structural and temporal results.
    # Introducing another index creates a seventh event.

    results["resource_grouping"]["resources"][0][
        "observations"
    ][0]["source_event_index"] = 999

    results["resource_grouping"]["resources"][0][
        "observations"
    ].reverse()

    with pytest.raises(
        ValidationError,
        match="references exceed event population",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def test_unavailable_structural_results_do_not_block_resources():

    payload = integrated_payload()

    for capability in (
        "frequency_dfg",
        "process_variants",
        "observed_repetitions",
        "inter_event_gaps",
        "observed_case_span",
        "processing_duration",
        "queue_waiting_time",
    ):

        fail(payload, capability)

    result = MiningResult.model_validate(payload)

    assert result.has_failures

    assert result.outcome_for(
        Capability.RESOURCE_GROUPING
    ).is_completed








def test_occurrence_global_denominators_must_agree():

    results = analytical_results()

    waiting = results["queue_waiting_time"]

    waiting["activities"][1]["support"] = support(
        "occurrence", 0, None, 0, "unavailable"
    )

    waiting["support"] = support(
        "occurrence", 1, None, 1, "partial"
    )

    with pytest.raises(
        ValidationError,
        match="Processing and waiting populations differ",
    ):

        MiningResult.model_validate(
            integrated_payload(results)
        )


def test_singleton_only_structural_result():

    results = {
        capability: OUTCOMES[
            "unavailable_result_payload"
        ](capability)
        for capability in (
            "frequency_dfg",
            "inter_event_gaps",
        )
    }

    payload = integrated_payload(results)

    payload["event_count"] = 2

    payload["case_count"] = 2

    result = MiningResult.model_validate(payload)

    graph = result.outcome_for(
        Capability.FREQUENCY_DFG
    ).result

    assert len(graph.activities) == 2

    assert graph.transitions == ()

    assert not result.has_failures


def test_unknown_source_case_rejected_with_complete_span_inventory():

    results = analytical_results()

    # Introduce one reference not otherwise represented
    # by the remaining completed analytical results.

    results["resource_grouping"]["resources"][0][
        "observations"
    ] = [
        RESOURCE["observation"](6, "9999"),
        RESOURCE["observation"](7, "9999"),
    ]

    results["resource_grouping"]["resources"][1][
        "observations"
    ] = [
        RESOURCE["observation"](3, "0002"),
        RESOURCE["observation"](4, "0002"),
    ]

    # Use the known span boundary of the first case so
    # the contradiction is detected as an identity conflict.

    results["resource_grouping"]["resources"][0][
        "observations"
    ][0]["source_event_index"] = 0

    payload = integrated_payload(results)

    fail(payload, "inter_event_gaps")

    fail(payload, "process_variants")

    fail(payload, "observed_repetitions")

    fail(payload, "processing_duration")

    fail(payload, "queue_waiting_time")

    with pytest.raises(
        ValidationError,
        match="Cross-result source observation identity differs",
    ):

        MiningResult.model_validate(payload)
