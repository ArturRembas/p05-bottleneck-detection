"""Experimental end-to-end benchmark for integrated mining.

Each worker processes one synthetic configuration.
Measurements do not constitute production capacity estimates.
"""

import argparse
import hashlib
import json
import platform
import resource
import runpy
import sys

from pathlib import Path
from time import perf_counter_ns


ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT))


from core.models.capabilities import Capability
from core.models.mining_result import MiningResult


BENCHMARK = runpy.run_path(
    str(ROOT / "tools/benchmark_quality_capabilities.py")
)

HELPERS = runpy.run_path(
    str(
        ROOT
        / "tests/integration/test_ingestion_acceptance.py"
    )
)

MINING = runpy.run_path(
    str(
        ROOT
        / "tests/integration/test_mining_service.py"
    )
)


def digest(value):

    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()


def elapsed_ms(start):

    return (perf_counter_ns() - start) / 1_000_000


def peak_rss_kib():

    # Linux reports ru_maxrss in KiB.
    return resource.getrusage(
        resource.RUSAGE_SELF
    ).ru_maxrss


def analytical_payload(result):

    outcomes = []

    for capability in Capability:

        outcome = result.outcome_for(capability)

        payload = outcome.model_dump(mode="json")

        if payload["result"] is not None:

            payload["result"].pop("provenance")

        outcomes.append(payload)

    return outcomes


def worker(profile, source_format, events, repetition):

    rows = BENCHMARK["generate_rows"](
        profile,
        events,
    )

    assert len(rows) == events

    encoder = BENCHMARK[
        "encode_csv"
        if source_format == "csv"
        else "encode_xes"
    ]

    source = encoder(rows)

    mapping = BENCHMARK["build_mapping"](
        HELPERS,
        source,
        tuple(rows[0]),
        profile,
        source_format,
    )

    service = HELPERS["make_service"](mapping)

    del rows

    timings = {}

    rss = {
        "before_ingestion_kib": peak_rss_kib(),
    }

    # Data generation, mapping construction and module imports
    # are excluded from the measured end-to-end interval.

    overall_start = perf_counter_ns()

    start = perf_counter_ns()

    ingestion = service.ingest(
        source,
        mapping,
        authorization_ref=HELPERS["AUTH_REF"],
        quality_report_ref=HELPERS["QUALITY_REF"],
    )

    timings["ingestion_ms"] = elapsed_ms(start)

    rss["after_ingestion_kib"] = peak_rss_kib()

    assert ingestion.is_successful

    assert ingestion.source_event_count == events

    assert len(ingestion.canonical_log.events) == events

    start = perf_counter_ns()

    output = MINING["run"](ingestion)

    timings["mining_service_ms"] = elapsed_ms(start)

    timings["end_to_end_ms"] = elapsed_ms(overall_start)

    rss["after_mining_kib"] = peak_rss_kib()

    result = output.mining_result

    assert not result.has_failures

    assert result.event_count == events

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 8

    assert sum(
        item.status == "skipped_not_implemented"
        for item in result.outcomes
    ) == 4

    start = perf_counter_ns()

    serialized = result.model_dump_json()

    timings["serialization_ms"] = elapsed_ms(start)

    rss["after_serialization_kib"] = peak_rss_kib()

    start = perf_counter_ns()

    restored = MiningResult.model_validate_json(
        serialized
    )

    timings["round_trip_validation_ms"] = elapsed_ms(start)

    rss["after_round_trip_kib"] = peak_rss_kib()

    assert restored == result

    assert restored.model_dump_json() == serialized

    result_bytes = len(
        serialized.encode("utf-8")
    )

    support = {}

    for capability in Capability:

        outcome = result.outcome_for(capability)

        if not outcome.is_completed:

            continue

        metric = outcome.result.support

        support[capability.value] = {
            "eligible_count": metric.eligible_count,
            "denominator": metric.denominator,
            "coverage_ratio": metric.coverage_ratio,
            "evidence_status": metric.evidence_status.value,
        }

    record = {
        "profile": profile,
        "source_format": source_format,
        "event_count": events,
        "case_count": result.case_count,
        "repetition": repetition,
        "python_version": platform.python_version(),
        "machine": platform.machine(),
        "timings_ms": timings,
        "rss": rss,
        "source_bytes": len(source),
        "mining_result_bytes": result_bytes,
        "bytes_per_event": result_bytes / events,
        "expansion_factor": result_bytes / len(source),
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "result_sha256": hashlib.sha256(
            serialized.encode("utf-8")
        ).hexdigest(),
        "analytical_sha256": digest(
            analytical_payload(result)
        ),
        "metric_support": support,
    }

    # Peak RSS includes setup, validation and fingerprinting.
    # It is a process high-water mark, not a phase allocation.

    record["rss"]["final_peak_kib"] = peak_rss_kib()

    return record


def main():

    parser = argparse.ArgumentParser(
        description=__doc__,
    )

    parser.add_argument(
        "--profile",
        required=True,
        choices=("P1", "P2", "P3"),
    )

    parser.add_argument(
        "--format",
        dest="source_format",
        required=True,
        choices=("csv", "xes"),
    )

    parser.add_argument(
        "--events",
        type=int,
        required=True,
    )

    parser.add_argument(
        "--repetition",
        type=int,
        default=1,
    )

    args = parser.parse_args()

    if args.events <= 0:

        parser.error("--events must be positive")

    if args.repetition <= 0:

        parser.error("--repetition must be positive")

    result = worker(
        args.profile,
        args.source_format,
        args.events,
        args.repetition,
    )

    print(
        json.dumps(
            result,
            sort_keys=True,
            ensure_ascii=True,
            allow_nan=False,
        )
    )


if __name__ == "__main__":

    main()
