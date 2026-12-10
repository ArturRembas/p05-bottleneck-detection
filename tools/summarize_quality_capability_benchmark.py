#!/usr/bin/env python3
"""Reconstruct the WP-M2-04 benchmark summary from recorded JSONL.

Packaging-time reconstruction of the original aggregation heredoc.
This script validates the recorded experiment inventory and digests;
it does not execute or remeasure the deterministic core.
"""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

PROFILES = {"P1": (1000, 10000, 50000),
            "P2": (1000, 10000, 40000),
            "P3": (990, 9990, 48000)}
FORMATS = ("csv", "xes")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identical(items, fields, label):
    for field in fields:
        require(len({item[field] for item in items}) == 1,
                f"Digest/count mismatch: {label}: {field}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", type=Path)
    parser.add_argument("output_csv", type=Path)
    args = parser.parse_args()

    records = [json.loads(line) for line in
               args.jsonl.read_text(encoding="utf-8").splitlines()
               if line.strip()]
    ordinary = [item for item in records if not item["instrumented"]]
    instrumented = [item for item in records if item["instrumented"]]
    require(len(ordinary) == 54, "Expected 54 ordinary records")
    require(len(instrumented) == 6, "Expected 6 instrumented records")

    groups = defaultdict(list)
    for item in ordinary:
        groups[item["profile"], item["format"], item["events"]].append(item)
    expected = {(p, f, n) for p, sizes in PROFILES.items()
                for f in FORMATS for n in sizes}
    require(set(groups) == expected, "Unexpected ordinary configuration inventory")

    print("=== EXPERIMENT INVENTORY ===")
    print("Ordinary executions:", len(ordinary))
    print("Instrumented executions:", len(instrumented))
    print("Configurations:", len(groups))
    print("\n=== SAME-INPUT REPRODUCIBILITY ===")
    for key, items in sorted(groups.items()):
        require(len(items) == 3, f"Expected three repeats: {key}")
        require({item["hash_seed"] for item in items} == {"1", "2", "3"},
                f"Unexpected hash seeds: {key}")
        identical(items, ("source_sha256", "events_digest", "evidence_digest",
                          "assessment_digest", "full_digest"), key)
        print("PASS:", *key)

    print("\n=== CSV/XES SEMANTIC EQUIVALENCE ===")
    cross_format = defaultdict(list)
    for item in ordinary:
        cross_format[item["profile"], item["events"]].append(item)
    require(len(cross_format) == 9, "Expected nine cross-format groups")
    for key, items in sorted(cross_format.items()):
        require(len(items) == 6 and {x["format"] for x in items} == set(FORMATS),
                f"Unexpected format inventory: {key}")
        identical(items, ("events_digest", "evidence_digest", "assessment_digest",
                          "candidate_occurrences", "eligible_processing",
                          "eligible_waiting"), key)
        print("PASS:", *key)

    print("\n=== ORDINARY BENCHMARK SUMMARY ===")
    print("Profile Format Events SourceMiB IngestMedian AssessmentMedian TotalMedian "
          "TotalMax EventsPerSec PeakRSSMiB")
    summaries = []
    for key, items in sorted(groups.items()):
        profile, source_format, events = key
        summary = {
            "profile": profile,
            "format": source_format,
            "events": events,
            "source_mib": items[0]["source_bytes"] / 1024**2,
            "ingestion_median_seconds": median(x["ingestion_seconds"] for x in items),
            "assessment_median_seconds": median(x["assessment_seconds"] for x in items),
            "total_median_seconds": median(x["total_seconds"] for x in items),
            "total_max_seconds": max(x["total_seconds"] for x in items),
            "median_events_per_second": median(x["events_per_second"] for x in items),
            "max_peak_rss_mib": max(x["peak_rss_mib"] for x in items),
            "candidate_occurrences": items[0]["candidate_occurrences"],
            "eligible_processing": items[0]["eligible_processing"],
            "eligible_waiting": items[0]["eligible_waiting"],
        }
        summaries.append(summary)
        print(f"{profile:7s} {source_format:6s} {events:6d} "
              f"{summary['source_mib']:9.3f} "
              f"{summary['ingestion_median_seconds']:12.6f} "
              f"{summary['assessment_median_seconds']:16.6f} "
              f"{summary['total_median_seconds']:11.6f} "
              f"{summary['total_max_seconds']:9.6f} "
              f"{summary['median_events_per_second']:12.2f} "
              f"{summary['max_peak_rss_mib']:10.2f}")

    print("\n=== INSTRUMENTED BENCHMARK SUMMARY ===")
    keys = [(x["profile"], x["format"], x["events"]) for x in instrumented]
    expected_large = {(p, f, sizes[-1]) for p, sizes in PROFILES.items() for f in FORMATS}
    require(set(keys) == expected_large and len(set(keys)) == len(keys),
            "Unexpected instrumented configuration inventory")
    for item in sorted(instrumented, key=lambda x: (x["profile"], x["format"], x["events"])):
        key = (item["profile"], item["format"], item["events"])
        require(item["full_digest"] == groups[key][0]["full_digest"],
                f"Instrumented digest mismatch: {key}")
        print("\n", *key, "observations", sep=" ")
        print(f"Instrumented ingestion: {item['ingestion_seconds']:.6f} s")
        print(f"Instrumented assessment: {item['assessment_seconds']:.6f} s")
        for metric, value in sorted(item["instrumentation"].items()):
            phase = metric.split(":")[0]
            seconds = value["seconds"]
            percentage = 100 * seconds / item[f"{phase}_seconds"]
            print(f"{metric}: {value['calls']} calls, {seconds:.6f} s, "
                  f"{percentage:.2f}% of phase")

    # Keep column order and CSV dialect of the original aggregation.
    # Use a new destination; never overwrite the recorded evidence.
    with args.output_csv.open("x", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=tuple(summaries[0]))
        writer.writeheader()
        writer.writerows(summaries)
    print("\n=== BENCHMARK VERIFICATION COMPLETED ===")


if __name__ == "__main__":
    main()
