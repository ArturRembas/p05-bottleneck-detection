"""Validate archived WP-M2-05 benchmark records and summary tables.

Standard library only. Does not execute mining or modify evidence.
Use --allow-missing-smoke only for partial evidence review.
"""
import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import median, quantiles

PROFILES = ("P1", "P2", "P3")
FORMATS = ("csv", "xes")
SIZES = (300, 3000, 12000, 30000)
CAPABILITIES = {
    "frequency_dfg", "process_variants", "observed_repetitions",
    "inter_event_gaps", "observed_case_span", "processing_duration",
    "queue_waiting_time", "resource_grouping",
}
PHASES = {
    "quality_assessment", "capability_projection", "mining_context",
    "temporal_context", "verification_index", "integrated_model_validation",
} | {f"{prefix}.{cap}" for prefix in ("algorithm", "verification") for cap in CAPABILITIES}
TIMINGS = {
    "ingestion_ms", "mining_service_ms", "end_to_end_ms",
    "serialization_ms", "round_trip_validation_ms",
}
RSS = (
    "before_ingestion_kib", "after_ingestion_kib", "after_mining_kib",
    "after_serialization_kib", "after_round_trip_kib", "final_peak_kib",
)
FINGERPRINTS = ("source_sha256", "result_sha256", "analytical_sha256")
STABLE = FINGERPRINTS + ("source_bytes", "mining_result_bytes", "metric_support")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def close(actual, expected, label):
    require(math.isclose(float(actual), expected, rel_tol=1e-9, abs_tol=1e-9),
            f"{label}: {actual} != {expected}")


def load_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def key(record):
    return record["profile"], record["source_format"], int(record["event_count"])


def validate_record(r):
    profile, fmt, n = key(r)
    require(profile in PROFILES and fmt in FORMATS and n in SIZES, f"Unknown configuration: {key(r)}")
    require(r["case_count"] == n // (30 if profile == "P3" else 10), f"Incorrect case count: {key(r)}")
    support = r["metric_support"]
    require(set(support) == CAPABILITIES, "Unexpected capability inventory")
    occ = n // 3 if profile == "P3" else n
    for metric in ("processing_duration", "queue_waiting_time"):
        s = support[metric]
        require(s["denominator"] == occ, f"Incorrect occurrence denominator: {key(r)}")
        require(s["eligible_count"] == (0 if profile == "P1" else occ), "Incorrect eligible count")
        require(s["evidence_status"] == ("unavailable" if profile == "P1" else "available"), "Incorrect temporal status")
    require(support["resource_grouping"]["eligible_count"] == (0 if profile == "P1" else n), "Incorrect resource count")
    require(set(r["timings_ms"]) == TIMINGS, "Unexpected timing inventory")
    require(all(math.isfinite(x) and x >= 0 for x in r["timings_ms"].values()), "Invalid timing")
    require(r["timings_ms"]["end_to_end_ms"] > 0, "Zero end-to-end time")
    require(set(r["rss"]) == set(RSS), "Unexpected RSS inventory")
    values = [r["rss"][name] for name in RSS]
    require(all(x > 0 for x in values) and values == sorted(values), "Invalid RSS high-water marks")
    require(r["source_bytes"] > 0 and r["mining_result_bytes"] > 0, "Invalid sizes")
    close(r["bytes_per_event"], r["mining_result_bytes"] / n, "Bytes/event")
    close(r["expansion_factor"], r["mining_result_bytes"] / r["source_bytes"], "Expansion factor")
    for f in FINGERPRINTS:
        require(isinstance(r[f], str) and len(r[f]) == 64 and
                all(c in "0123456789abcdef" for c in r[f]), f"Invalid fingerprint: {f}")


def grouped(records):
    groups = defaultdict(list)
    for r in records:
        validate_record(r)
        groups[key(r)].append(r)
    return groups


def validate_repetitions(rows, count, label):
    require(len(rows) == count and {r["repetition"] for r in rows} == set(range(1, count+1)),
            f"Wrong repetitions: {label}")


def stable(rows, reference, label):
    for r in rows:
        for f in STABLE:
            require(r[f] == reference[f], f"Fingerprint/payload mismatch: {label} {f}")


def verify(directory, allow_missing_smoke=False):
    full = load_jsonl(directory / "mining-benchmark-full.jsonl")
    inst = load_jsonl(directory / "mining-benchmark-instrumented.jsonl")
    require(len(full) == 120 and len(inst) == 24, "Incorrect worker counts")
    g, gi = grouped(full), grouped(inst)
    expected = {(p, f, n) for p in PROFILES for f in FORMATS for n in SIZES}
    require(set(g) == expected, "Incorrect main matrix")
    require(set(gi) == {k for k in expected if k[2] in (300, 12000)}, "Incorrect instrumented matrix")
    for k, rows in g.items():
        validate_repetitions(rows, 5, k)
        require(all(r["experiment_mode"] == "uninstrumented" for r in rows), "Wrong mode")
        stable(rows, rows[0], k)
    for p in PROFILES:
        for n in SIZES:
            a, b = g[p, "csv", n][0], g[p, "xes", n][0]
            require(a["source_sha256"] != b["source_sha256"] and a["result_sha256"] != b["result_sha256"],
                    "Source provenance fingerprints unexpectedly identical")
            require(a["analytical_sha256"] == b["analytical_sha256"] and a["metric_support"] == b["metric_support"],
                    f"Cross-format analytical mismatch: {p}/{n}")
    for k, rows in gi.items():
        validate_repetitions(rows, 1 if k[2] == 300 else 3, k)
        stable(rows, g[k][0], k)
        for r in rows:
            require(r["experiment_mode"] == "instrumented", "Wrong mode")
            require(set(r["phase_call_counts"]) == PHASES and set(r["phase_call_counts"].values()) == {1},
                    "Incorrect phase invocation counts")
            require(set(r["phase_timings_ms"]) == PHASES, "Incorrect phase inventory")
            require(all(math.isfinite(v) and v >= 0 for v in r["phase_timings_ms"].values()), "Invalid phase timing")
            require(r["phase_residual_ms"] >= 0, "Negative residual")
            total = sum(r["phase_timings_ms"].values())
            close(r["phase_accounted_ms"], total, "Accounted time")
            close(total + r["phase_residual_ms"], r["timings_ms"]["mining_service_ms"], "Phase time balance")

    with (directory / "mining-benchmark-full-summary.csv").open(newline="", encoding="utf-8") as f:
        summary = list(csv.DictReader(f))
    require(len(summary) == 24 and {key(r) for r in summary} == expected, "Incorrect main summary matrix")
    for row in summary:
        k = key(row)
        rs = g[k]
        first = rs[0]
        require(int(row["case_count"]) == first["case_count"] and int(row["repetitions"]) == 5,
                "Incorrect summary population")
        for m in TIMINGS:
            vs = [r["timings_ms"][m] for r in rs]
            q1, _, q3 = quantiles(vs, n=4, method="inclusive")
            for suffix, value in (("median", median(vs)), ("min", min(vs)), ("max", max(vs)), ("iqr", q3-q1)):
                close(row[f"{m}_{suffix}"], value, f"{k}/{m}/{suffix}")
        for f in ("source_bytes", "mining_result_bytes", "bytes_per_event", "expansion_factor"):
            close(row[f], first[f], f"{k}/{f}")
        close(row["json_mib"], first["mining_result_bytes"]/2**20, "JSON MiB")
        for field, stage in (("peak_rss_after_mining_mib", "after_mining_kib"), ("final_peak_rss_mib", "final_peak_kib")):
            close(row[field], max(r["rss"][stage] for r in rs)/1024, field)
        med = median(r["timings_ms"]["end_to_end_ms"] for r in rs)
        close(row["events_per_second"], k[2]*1000/med, "Events/s")
        i = SIZES.index(k[2])
        if i:
            n0 = SIZES[i-1]
            old = median(r["timings_ms"]["end_to_end_ms"] for r in g[k[0], k[1], n0])
            close(row["adjacent_scaling_exponent"], math.log(med/old)/math.log(k[2]/n0), "Alpha")
        else:
            require(not row["adjacent_scaling_exponent"], "Unexpected initial alpha")

    with (directory / "mining-benchmark-phase-summary.csv").open(newline="", encoding="utf-8") as f:
        phase_summary = list(csv.DictReader(f))
    require(len(phase_summary) == 264 and
            {(key(r), r["phase"]) for r in phase_summary} == {(k, m) for k in gi for m in PHASES},
            "Incorrect phase summary matrix")
    for row in phase_summary:
        rs = gi[key(row)]
        m = row["phase"]
        require(int(row["repetitions"]) == len(rs), "Incorrect phase repetitions")
        close(row["median_ms"], median(r["phase_timings_ms"][m] for r in rs), "Phase median")
        close(row["median_share_percent"],
              median(r["phase_timings_ms"][m]/r["timings_ms"]["mining_service_ms"]*100 for r in rs), "Phase share")

    smoke_path = directory / "mining-benchmark-smoke.jsonl"
    if smoke_path.is_file():
        smoke = load_jsonl(smoke_path)
        gs = grouped(smoke)
        require(len(smoke) == 12 and set(gs) == {k for k in expected if k[2] == 300}, "Incorrect smoke matrix")
        for k, rs in gs.items():
            validate_repetitions(rs, 2, k)
            stable(rs, g[k][0], k)
        print("Smoke records and fingerprints: 12/12")
    else:
        require(allow_missing_smoke, "Smoke evidence missing")
        print("NOTICE: Smoke JSONL absent; smoke comparison not independently repeated.")

    print("Main workers: 120/120; configurations: 24/24")
    print("Cross-format analytical equivalence: 12/12")
    print("Instrumented workers: 24/24; 22 phases each")
    print("Main summary rows verified: 24/24")
    print("Phase summary rows verified: 264/264")
    print("PASS: Available benchmark evidence is internally consistent.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--allow-missing-smoke", action="store_true")
    args = parser.parse_args()
    verify(args.directory, args.allow_missing_smoke)
