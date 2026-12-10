"""Diagnostic probes for inherited temporal evidence limitations.

These probes characterize current behavior. Acceptance of an
inconsistent internal object is reported explicitly rather than
counted as a successful conformance test.
"""

import json
import runpy
import sys

from dataclasses import replace
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT))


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


TESTS = ROOT / "tests" / "integration"

TC = runpy.run_path(
    str(TESTS / "test_temporal_mining_context.py")
)

QW = runpy.run_path(
    str(TESTS / "test_queue_waiting_time.py")
)

HELPERS = runpy.run_path(
    str(TESTS / "test_ingestion_acceptance.py")
)


PROCESSING = Capability.PROCESSING_DURATION

WAITING = Capability.QUEUE_WAITING_TIME


def limitation_payload(item):

    return {
        "source_event_index": item.source_event_index,
        "field": item.field.value,
        "diagnostic_code": item.diagnostic_code,
        "occurrence_anchor": item.occurrence_anchor,
        "capabilities": [
            capability.value
            for capability in item.capabilities
        ],
    }


def summarize_result(result):

    return {
        "global_status": result.support.evidence_status,
        "global_coverage": result.support.coverage_ratio,
        "eligible_count": result.support.eligible_count,
        "global_limitations": result.support.limitations,
        "activities": [
            {
                "activity": item.activity,
                "status": item.support.evidence_status,
                "coverage": item.support.coverage_ratio,
                "limitations": item.support.limitations,
                "mean_seconds": (
                    item.statistics.mean_seconds
                    if item.statistics is not None
                    else None
                ),
            }
            for item in result.activities
        ],
    }


def inspect_context(mining, quality):

    context = prepare_temporal_mining_context(
        mining,
        quality,
    )

    return {
        "processing": summarize_result(
            analyze_processing_duration(context)
        ),
        "waiting": summarize_result(
            analyze_queue_waiting_time(context)
        ),
    }


def emit(record):

    print(
        json.dumps(
            record,
            sort_keys=True,
            ensure_ascii=True,
            allow_nan=False,
        )
    )


def baseline(name, ingestion):

    mining, quality = TC["prepare"](ingestion)

    result = inspect_context(
        mining,
        quality,
    )

    emit({
        "kind": "baseline",
        "name": name,
        "limitations": [
            limitation_payload(item)
            for item
            in quality.temporal_assessment.redundant_endpoint_limitations
        ],
        "result": result,
    })

    return mining, quality, result


observed = []


def probe(name, mining, quality, limitations):

    modified_temporal = replace(
        quality.temporal_assessment,
        redundant_endpoint_limitations=limitations,
    )

    modified_quality = replace(
        quality,
        temporal_assessment=modified_temporal,
    )

    record = {
        "kind": "probe",
        "name": name,
        "limitations": [
            limitation_payload(item)
            for item in limitations
        ],
    }

    try:

        record["result"] = inspect_context(
            mining,
            modified_quality,
        )

    except ValueError as error:

        record["outcome"] = "REJECTED"

        record["error_type"] = type(error).__name__

        record["reason"] = str(error)

    else:

        record["outcome"] = "ACCEPTED"

    observed.append(record)

    emit(record)


def main():

    clean_mining, clean_quality, clean_result = baseline(
        "clean_lifecycle",
        TC["lifecycle_ingestion"](HELPERS),
    )

    start_mining, start_quality, start_result = baseline(
        "invalid_redundant_start",
        TC["lifecycle_ingestion"](
            HELPERS,
            invalid_redundant=True,
        ),
    )

    queue_mining, queue_quality, queue_result = baseline(
        "invalid_redundant_queue",
        QW["invalid_redundant_queue_ingestion"](
            HELPERS
        ),
    )

    start, = (
        start_quality.temporal_assessment
        .redundant_endpoint_limitations
    )

    queue, = (
        queue_quality.temporal_assessment
        .redundant_endpoint_limitations
    )

    assert (
        clean_quality.temporal_assessment
        .redundant_endpoint_limitations
        == ()
    )

    assert set(start.capabilities) == {
        PROCESSING,
        WAITING,
    }

    assert set(queue.capabilities) == {
        WAITING,
    }

    assert clean_result["processing"]["global_status"] == (
        "available"
    )

    assert clean_result["waiting"]["global_status"] == (
        "available"
    )

    assert start_result["processing"]["global_status"] == (
        "partial"
    )

    assert start_result["waiting"]["global_status"] == (
        "partial"
    )

    assert queue_result["processing"]["global_status"] == (
        "available"
    )

    assert queue_result["waiting"]["global_status"] == (
        "partial"
    )

    assert start_result["processing"]["activities"][0][
        "mean_seconds"
    ] == 600

    assert start_result["waiting"]["activities"][0][
        "mean_seconds"
    ] == 300

    # TE-07: missing limitations.

    probe(
        "TE-07a-omitted-start-limitation",
        start_mining,
        start_quality,
        (),
    )

    probe(
        "TE-07b-omitted-queue-limitation",
        queue_mining,
        queue_quality,
        (),
    )

    # TE-08: limitation without corresponding diagnostic.
    # Preserve the same occurrence and source index layout.

    probe(
        "TE-08a-artificial-start-limitation",
        clean_mining,
        clean_quality,
        (start,),
    )

    probe(
        "TE-08b-artificial-queue-limitation",
        clean_mining,
        clean_quality,
        (queue,),
    )

    # TE-09: valid but incomplete capability scope.

    probe(
        "TE-09a-start-limitation-processing-only",
        start_mining,
        start_quality,
        (
            replace(
                start,
                capabilities=(PROCESSING,),
            ),
        ),
    )

    probe(
        "TE-09b-start-limitation-waiting-only",
        start_mining,
        start_quality,
        (
            replace(
                start,
                capabilities=(WAITING,),
            ),
        ),
    )

    # TE-04: incompatible capability scope.

    probe(
        "TE-04a-queue-limitation-includes-processing",
        queue_mining,
        queue_quality,
        (
            replace(
                queue,
                capabilities=(PROCESSING, WAITING),
            ),
        ),
    )

    probe(
        "TE-04b-unsupported-capability",
        start_mining,
        start_quality,
        (
            replace(
                start,
                capabilities=(Capability.FREQUENCY_DFG,),
            ),
        ),
    )

    # TE-10: diagnostic identity not matching ingestion.

    probe(
        "TE-10a-artificial-diagnostic-code",
        start_mining,
        start_quality,
        (
            replace(
                start,
                diagnostic_code="SYNTHETIC_UNRELATED_DIAGNOSTIC",
            ),
        ),
    )

    probe(
        "TE-10b-missing-value-diagnostic-code",
        start_mining,
        start_quality,
        (
            replace(
                start,
                diagnostic_code="SOURCE_VALUE_MISSING",
            ),
        ),
    )

    # TE-11: duplicate structured evidence restriction.

    probe(
        "TE-11-duplicated-limitation",
        start_mining,
        start_quality,
        (start, start),
    )

    accepted = [
        item["name"]
        for item in observed
        if item["outcome"] == "ACCEPTED"
    ]

    rejected = [
        item["name"]
        for item in observed
        if item["outcome"] == "REJECTED"
    ]

    emit({
        "kind": "summary",
        "probes": len(observed),
        "accepted": accepted,
        "rejected": rejected,
    })


if __name__ == "__main__":

    main()
