"""WP-M2-06.14b: uninstrumented, isolated volume benchmark (Linux)."""
import argparse
import hashlib
import json
import os
import platform
import sys
from pathlib import Path
from time import perf_counter_ns

ROOT = Path(os.environ.get("P05_BENCHMARK_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import benchmark_mining as base
from core.models.capabilities import Capability
from core.models.detection import DetectionPolicy
from core.models.detection_result import DetectionResult
from core.services.detection_service import run_detection

def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def validate_signal(result, profile, events):
    """Independent arithmetic oracle for the inherited fixed five-activity generator."""
    names = ("Cutting", "Welding", "Inspection", "Assembly", "Packaging")
    cases = events // (30 if profile == "P3" else 10)
    gaps = {}
    for i, name in enumerate(names):
        count = cases * (1 if i == 4 else 2)
        gaps[(name, names[(i + 1) % 5])] = (count, count * (300 if profile == "P3" else 1200), 2 if profile == "P3" else 1)
        if profile == "P3":
            gaps[(name, name)] = (4 * cases, 1800 * cases, 1)
    assert not result.has_failures
    assert result.l3.not_assessed and not result.l3.targets
    assert result.l1.execution_status == "completed"
    assert result.l2.execution_status == "completed"
    assert result.provenance.event_count == events and result.provenance.case_count == cases
    assert {t.target.identity for t in result.l1.targets} == set(gaps)
    for t in (*result.l1.targets, *result.reference_comparator.entries):
        count, total_s, rank = gaps[t.target.identity]
        assert t.support.eligible_count == count
        assert t.support.denominator == count
        assert t.support.distinct_case_count == cases
        assert t.score.sample_count == count
        assert t.score.total_duration_microseconds == total_s * 1_000_000
        assert t.rank == rank
    assert len(result.reference_comparator.entries) == len(gaps)
    assert {t.target.identity for t in result.l2.targets} == {(n,) for n in names}
    for t in result.l2.targets:
        assert t.support.denominator == 2 * cases
        if profile == "P1":
            assert t.support.eligible_count == 0
            assert t.score is None and t.rank is None
            assert t.ranking_status == "unavailable"
        else:
            assert t.support.eligible_count == 2 * cases
            assert t.support.distinct_case_count == cases
            assert t.score.sample_count == 2 * cases
            assert t.score.total_duration_microseconds == 600 * cases * 1_000_000
            assert t.rank == 1
    assert len(result.findings) == len(gaps) + (0 if profile == "P1" else 5)

def worker(profile, source_format, events, repetition):
    rows = base.BENCHMARK["generate_rows"](profile, events)
    assert len(rows) == events
    encoder = base.BENCHMARK["encode_csv" if source_format == "csv" else "encode_xes"]
    source = encoder(rows)
    mapping = base.BENCHMARK["build_mapping"](base.HELPERS, source, tuple(rows[0]), profile, source_format)
    service = base.HELPERS["make_service"](mapping)
    del rows
    policy = DetectionPolicy(min_observations=3, min_distinct_cases=3)
    ref = f"benchmark:{profile}:{source_format}:{events}"
    timings = {}
    rss = {"before_ingestion_kib": base.peak_rss_kib()}
    overall_start = perf_counter_ns()
    start = perf_counter_ns()
    ingestion = service.ingest(source, mapping, authorization_ref=base.HELPERS["AUTH_REF"],
                               quality_report_ref=base.HELPERS["QUALITY_REF"])
    timings["ingestion_ms"] = base.elapsed_ms(start)
    rss["after_ingestion_kib"] = base.peak_rss_kib()
    assert ingestion.is_successful and ingestion.source_event_count == events
    assert len(ingestion.canonical_log.events) == events
    start = perf_counter_ns()
    output = base.MINING["run"](ingestion)
    timings["mining_service_ms"] = base.elapsed_ms(start)
    timings["mining_pipeline_ms"] = base.elapsed_ms(overall_start)
    rss["after_mining_kib"] = base.peak_rss_kib()
    mining = output.mining_result
    start = perf_counter_ns()
    result = run_detection(mining, policy, mining_artifact_ref=ref)
    timings["detection_ms"] = base.elapsed_ms(start)
    timings["end_to_end_ms"] = base.elapsed_ms(overall_start)
    rss["after_detection_kib"] = base.peak_rss_kib()
    start = perf_counter_ns()
    serialized = result.model_dump_json()
    timings["serialization_ms"] = base.elapsed_ms(start)
    rss["after_serialization_kib"] = base.peak_rss_kib()
    start = perf_counter_ns()
    restored = DetectionResult.model_validate_json(serialized)
    timings["round_trip_validation_ms"] = base.elapsed_ms(start)
    rss["after_round_trip_kib"] = base.peak_rss_kib()
    assert restored == result and restored.model_dump_json() == serialized
    del restored

    # All checks and large mining serialization follow the primary RSS and timing samples.
    assert not mining.has_failures and mining.event_count == events
    assert len(mining.outcomes) == 12
    assert sum(o.is_completed for o in mining.outcomes) == 8
    assert sum(o.status == "skipped_not_implemented" for o in mining.outcomes) == 4
    prov = result.provenance
    assert prov.mining_artifact_ref == ref
    assert prov.canonical_log_sha256 == mining.canonical_log_sha256
    assert prov.mapping_revision_fingerprint == mining.mapping_revision_fingerprint
    assert prov.original_capability_report_ref == mining.original_capability_report.capability_report_ref
    assert prov.execution_capability_report_ref == mining.execution_capability_report.capability_report_ref
    assert result.policy == policy
    validate_signal(result, profile, events)
    mining_json = mining.model_dump_json()
    mining_sha = sha(mining_json)
    mining_bytes = len(mining_json.encode("utf-8"))
    del mining_json
    mining_analytical = base.digest(base.analytical_payload(mining))
    support = {}
    for capability in Capability:
        outcome = mining.outcome_for(capability)
        if outcome.is_completed:
            metric = outcome.result.support
            support[capability.value] = {
                "eligible_count": metric.eligible_count, "denominator": metric.denominator,
                "coverage_ratio": metric.coverage_ratio, "evidence_status": metric.evidence_status.value,
            }

    # Secondary warm service measurements: one extra untimed warm-up, then three calls.
    # These are deliberately excluded from primary end-to-end/RSS stages.
    warmup = run_detection(mining, policy, mining_artifact_ref=ref)
    assert warmup.model_dump_json() == serialized
    del warmup
    warm = []
    for _ in range(3):
        start = perf_counter_ns()
        again = run_detection(mining, policy, mining_artifact_ref=ref)
        warm.append(base.elapsed_ms(start))
        assert again.model_dump_json() == serialized
        del again
    assert sha(mining.model_dump_json()) == mining_sha
    analytical = result.model_dump(mode="json")
    analytical.pop("provenance")
    record = {
        "profile": profile, "source_format": source_format, "event_count": events,
        "case_count": result.provenance.case_count, "repetition": repetition,
        "python_version": platform.python_version(), "machine": platform.machine(),
        "hash_seed": os.environ.get("PYTHONHASHSEED"),
        "policy": policy.model_dump(mode="json"),
        "source_bytes": len(source), "source_sha256": hashlib.sha256(source).hexdigest(),
        "mining_result_sha256": mining_sha, "mining_result_bytes": mining_bytes,
        "mining_analytical_sha256": mining_analytical, "metric_support": support,
        "detection_result_sha256": sha(serialized),
        "detection_analytical_sha256": base.digest(analytical),
        "detection_result_bytes": len(serialized.encode("utf-8")),
        "timings_ms": timings, "rss": rss, "warm_detection_ms": warm,
        "detection_overhead_percent": timings["detection_ms"] / (timings["ingestion_ms"] + timings["mining_service_ms"]) * 100,
        "counts": {
            "l1_targets": len(result.l1.targets), "l2_targets": len(result.l2.targets),
            "l1_observations": result.l1.aggregate_support.eligible_count,
            "l2_observations": result.l2.aggregate_support.eligible_count,
            "findings": len(result.findings), "reference_entries": len(result.reference_comparator.entries),
        },
        "checks": {"round_trip": True, "warm_payload_identity": True, "warm_source_immutability": True,
                   "arithmetic_oracle": True, "provenance": True},
    }
    rss["final_peak_kib"] = base.peak_rss_kib()
    return record

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, choices=("P1", "P2", "P3"))
    parser.add_argument("--format", dest="source_format", required=True, choices=("csv", "xes"))
    parser.add_argument("--events", type=int, required=True)
    parser.add_argument("--repetition", type=int, default=1)
    args = parser.parse_args()
    if args.events < 300 or args.events % 30 or args.repetition <= 0:
        parser.error("Use positive repetitions and event counts >= 300 divisible by 30")
    print(json.dumps(worker(**vars(args)), sort_keys=True, allow_nan=False))

if __name__ == "__main__":
    main()
