"""End-to-end CSV/XES semantic equivalence for integrated mining.

Equivalent sources must produce equivalent analytical evidence,
while preserving their distinct source and mapping provenance.
"""

import csv
import hashlib
import io
import runpy

import xml.etree.ElementTree as ET

from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.models.capabilities import Capability
from core.models.mining_result import MiningResult


ROOT = Path(__file__).resolve().parents[2]

HERE = Path(__file__).resolve().parent


MS = runpy.run_path(
    str(HERE / "test_mining_service.py")
)

BENCHMARK = runpy.run_path(
    str(ROOT / "tools/benchmark_quality_capabilities.py")
)


PROFILES = (
    "P1",
    "P2",
    "P2-partial",
    "P2-zero",
    "P3",
    "P3-redundant",
)

BASE = datetime(
    2026, 10, 1, 8, 0,
    tzinfo=timezone.utc,
)

SEQUENCES = {
    "0001": ("A", "B", "A"),
    "0002": ("A", "B", "C"),
}

RESOURCES = {
    "A": "M01",
    "B": "M02",
    "C": "M03",
}


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


def timestamp(seconds):

    return (
        BASE + timedelta(seconds=seconds)
    ).isoformat()


def reference_rows(profile):

    rows = []

    for case_number, (case_id, activities) in enumerate(
        SEQUENCES.items()
    ):

        for position, activity in enumerate(activities):

            offset = case_number * 10000 + position * 1200

            instance = f"{case_id}-{position}"

            queue = timestamp(offset)

            start = timestamp(offset + 300)

            completion = timestamp(offset + 900)

            resource = RESOURCES[activity]

            if profile == "P1":

                rows.append({
                    "case_id": case_id,
                    "activity": activity,
                    "timestamp": completion,
                })

                continue

            if profile.startswith("P2"):

                if (
                    profile == "P2-partial"
                    and activity == "C"
                ):

                    start = ""
                    resource = ""

                if (
                    profile == "P2-zero"
                    and case_number == 0
                    and position == 0
                ):

                    queue = start

                rows.append({
                    "case_id": case_id,
                    "activity": activity,
                    "timestamp": completion,
                    "activity_instance_id": instance,
                    "resource_id": resource,
                    "start_timestamp": start,
                    "queue_entry": queue,
                })

                continue

            for lifecycle, instant in (
                ("queue_entry", queue),
                ("start", start),
                ("complete", completion),
            ):

                row = {
                    "case_id": case_id,
                    "activity": activity,
                    "timestamp": instant,
                    "activity_instance_id": instance,
                    "resource_id": resource,
                    "lifecycle": lifecycle,
                }

                if profile == "P3-redundant":

                    row["start_timestamp"] = (
                        "invalid-start"
                        if (
                            case_number == 0
                            and position == 0
                            and lifecycle == "complete"
                        )
                        else ""
                    )

                rows.append(row)

    return rows


def serialize_csv(rows):

    buffer = io.StringIO(newline="")

    writer = csv.DictWriter(
        buffer,
        fieldnames=tuple(rows[0]),
        lineterminator="\n",
    )

    writer.writeheader()

    writer.writerows(rows)

    return buffer.getvalue().encode("utf-8")


def serialize_xes(rows):

    log = ET.Element(
        "log",
        xmlns="http://www.xes-standard.org/",
    )

    traces = {}

    for row in rows:

        case_id = row["case_id"]

        if case_id not in traces:

            trace = ET.SubElement(log, "trace")

            ET.SubElement(
                trace,
                "string",
                key="case_id",
                value=case_id,
            )

            traces[case_id] = trace

        event = ET.SubElement(
            traces[case_id],
            "event",
        )

        for field, value in row.items():

            if field == "case_id" or value == "":

                continue

            kind = "string"

            if field in {
                "timestamp",
                "start_timestamp",
                "queue_entry",
            }:

                # An invalid temporal string is deliberately
                # retained as a string for normalizer testing.

                if value != "invalid-start":

                    kind = "date"

            ET.SubElement(
                event,
                kind,
                key=field,
                value=value,
            )

    return ET.tostring(
        log,
        encoding="utf-8",
        xml_declaration=True,
    )


def ingest(helpers, profile, source_format):

    rows = reference_rows(profile)

    source = (
        serialize_csv(rows)
        if source_format == "csv"
        else serialize_xes(rows)
    )

    mapping = BENCHMARK["build_mapping"](
        helpers,
        source,
        tuple(rows[0]),
        profile.split("-")[0],
        source_format,
    )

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

    assert result.mapping_context.source_format == (
        source_format
    )

    assert result.mapping_context.input_sha256 == (
        hashlib.sha256(source).hexdigest()
    )

    assert result.source_event_count == len(rows)

    assert len(result.canonical_log.events) == len(rows)

    return result


def analytical(result, capability):

    outcome = result.outcome_for(capability)

    assert outcome.is_completed

    assert outcome.result is not None

    return outcome.result


def assert_numerical_oracles(profile, result):

    lifecycle = profile.startswith("P3")

    event_count = 18 if lifecycle else 6

    assert not result.has_failures

    assert result.event_count == event_count

    assert result.case_count == 2

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 8

    assert sum(
        item.status == "skipped_not_implemented"
        for item in result.outcomes
    ) == 4

    # Independent reference graph.

    expected_edges = Counter({
        ("A", "B"): 2,
        ("B", "A"): 1,
        ("B", "C"): 1,
    })

    if lifecycle:

        expected_edges.update({
            ("A", "A"): 6,
            ("B", "B"): 4,
            ("C", "C"): 2,
        })

    graph = analytical(
        result,
        Capability.FREQUENCY_DFG,
    )

    assert {
        item.transition: item.count
        for item in graph.transitions
    } == expected_edges

    assert {
        item.activity: item.count
        for item in graph.activities
    } == {
        "A": 9 if lifecycle else 3,
        "B": 6 if lifecycle else 2,
        "C": 3 if lifecycle else 1,
    }

    variants = analytical(
        result,
        Capability.PROCESS_VARIANTS,
    )

    expected_variants = {
        case_id: (
            tuple(
                activity
                for activity in sequence
                for _ in range(3)
            )
            if lifecycle
            else sequence
        )
        for case_id, sequence in SEQUENCES.items()
    }

    assert {
        case_id: variant.activities
        for variant in variants.variants
        for case_id in variant.case_ids
    } == expected_variants

    repetitions = analytical(
        result,
        Capability.OBSERVED_REPETITIONS,
    )

    expected_repetitions = (
        {
            ("0001", "A"): (0, 1, 2, 6, 7, 8),
            ("0001", "B"): (3, 4, 5),
            ("0002", "A"): (9, 10, 11),
            ("0002", "B"): (12, 13, 14),
            ("0002", "C"): (15, 16, 17),
        }
        if lifecycle
        else {
            ("0001", "A"): (0, 2),
        }
    )

    assert {
        (item.case_id, item.activity):
            item.source_event_indices
        for item in repetitions.repetitions
    } == expected_repetitions

    gaps = analytical(
        result,
        Capability.INTER_EVENT_GAPS,
    )

    observed_gaps = Counter(
        (
            gap.target_timestamp
            - gap.source_timestamp
        ).total_seconds()
        for target in gaps.transitions
        for gap in target.evidence
    )

    expected_gaps = (
        Counter({300: 10, 600: 6})
        if lifecycle
        else Counter({1200: 4})
    )

    assert observed_gaps == expected_gaps

    assert gaps.support.eligible_count == (
        event_count - 2
    )

    spans = analytical(
        result,
        Capability.OBSERVED_CASE_SPAN,
    )

    assert spans.support.eligible_count == 2

    assert spans.statistics.mean_seconds == (
        3300 if lifecycle else 2400
    )

    expected_eligible = {
        "P1": 0,
        "P2-partial": 5,
    }.get(profile, 6)

    expected_status = (
        "unavailable"
        if profile == "P1"
        else "partial"
        if profile in {
            "P2-partial",
            "P3-redundant",
        }
        else "available"
    )

    for capability, duration in (
        (Capability.PROCESSING_DURATION, 600),
        (Capability.QUEUE_WAITING_TIME, 300),
    ):

        temporal = analytical(
            result,
            capability,
        )

        assert temporal.candidate_occurrence_count == 6

        assert temporal.support.denominator == 6

        assert temporal.support.eligible_count == (
            expected_eligible
        )

        assert temporal.support.evidence_status == (
            expected_status
        )

        actual_durations = sorted(
            interval.duration_microseconds
            for target in temporal.activities
            for interval in target.evidence
        )

        expected_durations = (
            [duration * 1_000_000]
            * expected_eligible
        )

        if (
            profile == "P2-zero"
            and capability == Capability.QUEUE_WAITING_TIME
        ):

            expected_durations[0] = 0

        assert actual_durations == expected_durations

        by_activity = {
            item.activity: item
            for item in temporal.activities
        }

        if profile == "P2-partial":

            assert by_activity["C"].support.eligible_count == 0

            assert by_activity["C"].statistics is None

        if profile == "P3-redundant":

            assert by_activity["A"].support.evidence_status == (
                "partial"
            )

            assert by_activity["A"].support.coverage_ratio == 1.0

            assert any(
                "invalid redundant endpoint" in item
                for item in by_activity["A"].support.limitations
            )

            assert by_activity["B"].support.evidence_status == (
                "available"
            )

    grouping = analytical(
        result,
        Capability.RESOURCE_GROUPING,
    )

    expected_resources = (
        {}
        if profile == "P1"
        else {
            "M01": 9 if lifecycle else 3,
            "M02": 6 if lifecycle else 2,
            **(
                {}
                if profile == "P2-partial"
                else {"M03": 3 if lifecycle else 1}
            ),
        }
    )

    assert {
        item.resource_id: item.observation_count
        for item in grouping.resources
    } == expected_resources

    assert grouping.support.eligible_count == sum(
        expected_resources.values()
    )


@pytest.mark.parametrize("profile", PROFILES)
def test_csv_xes_end_to_end_equivalence(
    helpers,
    profile,
):

    csv_ingestion = ingest(
        helpers,
        profile,
        "csv",
    )

    xes_ingestion = ingest(
        helpers,
        profile,
        "xes",
    )

    # Equivalent canonical observations, including
    # source indices because source ordering is preserved.

    assert csv_ingestion.canonical_log.events == (
        xes_ingestion.canonical_log.events
    )

    assert csv_ingestion.mapping_context.input_sha256 != (
        xes_ingestion.mapping_context.input_sha256
    )

    assert csv_ingestion.mapping_context.revision_fingerprint != (
        xes_ingestion.mapping_context.revision_fingerprint
    )

    csv_output = MS["run"](csv_ingestion)

    xes_output = MS["run"](xes_ingestion)

    csv_result = csv_output.mining_result

    xes_result = xes_output.mining_result

    # Check each format against independent numerical
    # expectations, not merely against the other format.

    assert_numerical_oracles(profile, csv_result)

    assert_numerical_oracles(profile, xes_result)

    assert (
        csv_output.quality_assessment.temporal_assessment.occurrences
        == xes_output.quality_assessment.temporal_assessment.occurrences
    )

    assert (
        csv_output.quality_assessment.temporal_assessment.redundant_endpoint_limitations
        == xes_output.quality_assessment.temporal_assessment.redundant_endpoint_limitations
    )

    for capability in Capability:

        csv_outcome = csv_result.outcome_for(capability)

        xes_outcome = xes_result.outcome_for(capability)

        assert csv_outcome.assessment == xes_outcome.assessment

        assert csv_outcome.status == xes_outcome.status

        assert csv_outcome.failure_code == xes_outcome.failure_code

        if not csv_outcome.is_completed:

            assert csv_outcome.result is None

            assert xes_outcome.result is None

            continue

        left = csv_outcome.result

        right = xes_outcome.result

        # Exclude only the format-specific provenance.
        # All actual analytical fields must remain equal.

        assert left.model_dump(
            mode="json",
            exclude={"provenance"},
        ) == right.model_dump(
            mode="json",
            exclude={"provenance"},
        )

        for result, ingestion in (
            (left, csv_ingestion),
            (right, xes_ingestion),
        ):

            assert result.provenance.canonical_log_sha256 == (
                ingestion.mapping_context.canonical_log_sha256
            )

            assert result.provenance.mapping_revision_fingerprint == (
                ingestion.mapping_context.revision_fingerprint
            )

        assert left.provenance != right.provenance


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("source_format", ("csv", "xes"))
def test_same_format_mining_reproducibility(
    helpers,
    profile,
    source_format,
):

    first_ingestion = ingest(
        helpers,
        profile,
        source_format,
    )

    second_ingestion = ingest(
        helpers,
        profile,
        source_format,
    )

    assert first_ingestion == second_ingestion

    first = MS["run"](first_ingestion)

    second = MS["run"](second_ingestion)

    assert first == second

    serialized = first.mining_result.model_dump_json()

    assert second.mining_result.model_dump_json() == serialized

    restored = MiningResult.model_validate_json(serialized)

    assert restored == first.mining_result

    assert restored.model_dump_json() == serialized

    assert_numerical_oracles(
        profile,
        restored,
    )
