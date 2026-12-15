"""Reproducible experimental benchmark for WP-M2-04.

Primary measurements and instrumented measurements are separate.
Each worker executes in a fresh Python process.

Synthetic approval and authorization providers are used.
This is not a production workload or concurrency benchmark.
"""

import argparse
import csv
import hashlib
import io
import json
import os
import resource
import runpy
import subprocess
import sys
import xml.etree.ElementTree as ET

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter


ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT))


PROFILES = {
    "P1": (1000, 10000, 50000),
    "P2": (1000, 10000, 40000),
    "P3": (990, 9990, 48000),
}

FORMATS = ("csv", "xes")

BASE_TIME = datetime(
    2026, 10, 1, 8, 0,
    tzinfo=timezone.utc,
)

ACTIVITIES = (
    "Cutting",
    "Welding",
    "Inspection",
    "Assembly",
    "Packaging",
)

RULE = "case_activity_instance"

LIFECYCLE_MAPPING = {
    "queue_entry": "queue_entry",
    "start": "start",
    "complete": "complete",
}

REPORT_REF = "benchmark-capability-001"


def timestamp(offset):

    return (
        BASE_TIME + timedelta(seconds=offset)
    ).isoformat().replace("+00:00", "Z")


def generate_rows(profile, event_count):

    if profile == "P3":

        assert event_count % 3 == 0

        occurrence_count = event_count // 3

    else:

        occurrence_count = event_count

    rows = []

    for index in range(occurrence_count):

        case_number = index // 10

        position = index % 10

        case_id = f"P{case_number:06d}"

        activity = ACTIVITIES[
            position % len(ACTIVITIES)
        ]

        instance_id = f"I{index:09d}"

        resource_id = (
            f"M{position % len(ACTIVITIES):02d}"
        )

        offset = position * 1200

        queue = timestamp(offset)

        start = timestamp(offset + 300)

        complete = timestamp(offset + 900)

        common = {
            "case_id": case_id,
            "activity": activity,
        }

        if profile == "P1":

            rows.append({
                **common,
                "timestamp": complete,
            })

        elif profile == "P2":

            rows.append({
                **common,
                "timestamp": complete,
                "activity_instance_id": instance_id,
                "resource_id": resource_id,
                "start_timestamp": start,
                "queue_entry": queue,
            })

        elif profile == "P3":

            for lifecycle, instant in (
                ("queue_entry", queue),
                ("start", start),
                ("complete", complete),
            ):

                rows.append({
                    **common,
                    "timestamp": instant,
                    "activity_instance_id": instance_id,
                    "resource_id": resource_id,
                    "lifecycle": lifecycle,
                })

        else:

            raise ValueError(
                f"Unsupported profile: {profile}"
            )

    assert len(rows) == event_count

    return rows


def encode_csv(rows):

    buffer = io.StringIO(newline="")

    writer = csv.DictWriter(
        buffer,
        fieldnames=tuple(rows[0]),
        lineterminator="\n",
    )

    writer.writeheader()

    writer.writerows(rows)

    return buffer.getvalue().encode("utf-8")


def encode_xes(rows):

    log = ET.Element(
        "log",
        {"xmlns": "http://www.xes-standard.org/"},
    )

    current_case = None

    trace = None

    temporal_fields = {
        "timestamp",
        "start_timestamp",
        "queue_entry",
    }

    for row in rows:

        if row["case_id"] != current_case:

            current_case = row["case_id"]

            trace = ET.SubElement(log, "trace")

            ET.SubElement(
                trace,
                "string",
                {
                    "key": "case_id",
                    "value": current_case,
                },
            )

        event = ET.SubElement(trace, "event")

        for key, value in row.items():

            if key == "case_id":

                continue

            tag = (
                "date"
                if key in temporal_fields
                else "string"
            )

            ET.SubElement(
                event,
                tag,
                {
                    "key": key,
                    "value": value,
                },
            )

    return ET.tostring(
        log,
        encoding="utf-8",
        xml_declaration=True,
    )


def build_source(profile, source_format, event_count):

    rows = generate_rows(
        profile,
        event_count,
    )

    fields = tuple(rows[0])

    if source_format == "csv":

        source = encode_csv(rows)

    else:

        source = encode_xes(rows)

    return source, fields


def build_mapping(
    helpers,
    source,
    fields,
    profile,
    source_format,
):

    from core.models.mapping import EventLogMapping

    semantics = (
        "lifecycle"
        if profile == "P3"
        else "completion"
    )

    original = helpers["make_mapping"](
        source,
        source_format=source_format,
        semantics=semantics,
    )

    payload = original.to_contract_dict()

    selectors = {}

    for field in fields:

        if source_format == "csv":

            scope = "csv_column"

        elif field == "case_id":

            scope = "xes_trace_attribute"

        else:

            scope = "xes_event_attribute"

        selectors[field] = {
            "scope": scope,
            "name": field,
        }

    payload["field_mapping"] = selectors

    transformations = payload["transformations"]

    for key in (
        "correlation_rule",
        "resource_role",
        "lifecycle_mapping",
    ):

        transformations.pop(key, None)

    if profile in ("P2", "P3"):

        transformations["resource_role"] = "machine"

    if profile == "P3":

        transformations["correlation_rule"] = RULE

        transformations["lifecycle_mapping"] = (
            LIFECYCLE_MAPPING
        )

    return EventLogMapping.model_validate(payload)


def stable_digest(value):

    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")

    return hashlib.sha256(payload).hexdigest()


def install_instrumentation(phase, metrics):

    from core.models import mapping_context

    from core.ingestion import normalizer

    from core.capabilities import (
        occurrence_grouping,
        structural,
        temporal,
    )

    def instrument(module, attribute, metric):

        original = getattr(module, attribute)

        def wrapped(*args, **kwargs):

            key = f"{phase['name']}:{metric}"

            start = perf_counter()

            try:

                return original(*args, **kwargs)

            finally:

                metrics[key]["calls"] += 1

                metrics[key]["seconds"] += (
                    perf_counter() - start
                )

        setattr(module, attribute, wrapped)

    instrument(
        mapping_context,
        "canonical_log_sha256",
        "canonical_fingerprint",
    )

    for module in (
        normalizer,
        occurrence_grouping,
        structural,
    ):

        instrument(
            module,
            "detect_potential_duplicates",
            "duplicate_detection",
        )

    instrument(
        temporal,
        "resolve_occurrence_evidence",
        "occurrence_resolution",
    )


def verify_result(
    profile,
    event_count,
    ingestion,
    result,
):

    from core.models.capabilities import (
        Capability,
        ImplementationStatus,
    )

    log = ingestion.canonical_log

    quality = result.quality_report

    temporal = result.temporal_assessment

    assert len(log.events) == event_count

    assert quality.counts.input_event_count == event_count

    assert quality.counts.normalized_event_count == event_count

    assert quality.counts.excluded_event_count == 0

    expected_occurrences = (
        event_count // 3
        if profile == "P3"
        else event_count
    )

    expected_intervals = (
        0
        if profile == "P1"
        else expected_occurrences
    )

    assert len(
        temporal.occurrences
    ) == expected_occurrences

    assert len(
        temporal.eligible_processing_occurrences
    ) == expected_intervals

    assert len(
        temporal.eligible_waiting_occurrences
    ) == expected_intervals

    assert not temporal.redundant_endpoint_limitations

    assert all(
        not occurrence.association_ambiguities
        for occurrence in temporal.occurrences
    )

    assert not quality.assessment_diagnostics.issues

    entries = {
        item.capability: item
        for item in result.capability_report.assessments
    }

    assert set(entries) == set(Capability)

    for name in (
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ):

        entry = entries[name]

        expected_status = (
            "unavailable"
            if profile == "P1"
            else "available"
        )

        assert entry.evidence_status == expected_status

        assert (
            entry.coverage.eligible_count
            == expected_intervals
        )

        assert (
            entry.coverage.denominator
            == expected_occurrences
        )

    assert all(
        entry.implementation_status
        == ImplementationStatus.NOT_IMPLEMENTED
        for entry in entries.values()
    )

    if profile != "P1":

        for occurrence in temporal.occurrences:

            assert (
                occurrence.completion.instant
                - occurrence.start.instant
            ).total_seconds() == 600

            assert (
                occurrence.start.instant
                - occurrence.queue_entry.instant
            ).total_seconds() == 300

    return expected_occurrences, expected_intervals


def worker(args):

    from core.services.quality_service import (
        assess_quality_and_capabilities,
    )

    helpers = runpy.run_path(
        str(
            ROOT
            / "tests/integration/test_ingestion_acceptance.py"
        )
    )

    # Dataset generation and provider setup are not timed.

    source, fields = build_source(
        args.profile,
        args.source_format,
        args.events,
    )

    mapping = build_mapping(
        helpers,
        source,
        fields,
        args.profile,
        args.source_format,
    )

    service = helpers["make_service"](mapping)

    phase = {"name": "setup"}

    metrics = defaultdict(
        lambda: {
            "calls": 0,
            "seconds": 0.0,
        }
    )

    if args.instrumented:

        install_instrumentation(
            phase,
            metrics,
        )

    phase["name"] = "ingestion"

    start = perf_counter()

    ingestion = service.ingest(
        source,
        mapping,
        authorization_ref=helpers["AUTH_REF"],
        quality_report_ref=helpers["QUALITY_REF"],
    )

    ingestion_seconds = perf_counter() - start

    if not ingestion.is_successful:

        raise RuntimeError(
            ingestion.diagnostics.model_dump_json()
        )

    phase["name"] = "assessment"

    start = perf_counter()

    result = assess_quality_and_capabilities(
        ingestion,
        capability_report_ref=REPORT_REF,
    )

    assessment_seconds = perf_counter() - start

    phase["name"] = "verification"

    # Linux ru_maxrss is expressed in KiB.
    # This includes the worker setup and source generation.
    # Verification and digest generation occur afterwards.

    peak_rss_mib = (
        resource.getrusage(
            resource.RUSAGE_SELF
        ).ru_maxrss / 1024
    )

    occurrences, intervals = verify_result(
        args.profile,
        args.events,
        ingestion,
        result,
    )

    canonical_events = [
        event.model_dump(mode="json")
        for event in ingestion.canonical_log.events
    ]

    occurrence_evidence = [
        item.model_dump(mode="json")
        for item in result.temporal_assessment.occurrences
    ]

    assessments = [
        item.model_dump(mode="json")
        for item in result.capability_report.assessments
    ]

    # These digests exclude format-specific provenance,
    # enabling equivalence checks across CSV and XES.

    events_digest = stable_digest(canonical_events)

    evidence_digest = stable_digest(occurrence_evidence)

    assessment_digest = stable_digest(assessments)

    # This digest includes source-specific provenance and
    # must match between repetitions of the same input.

    full_digest = stable_digest({
        "quality": result.quality_report.model_dump(
            mode="json"
        ),
        "capabilities": result.capability_report.model_dump(
            mode="json"
        ),
        "context": result.mapping_context.model_dump(
            mode="json"
        ),
        "events_digest": events_digest,
        "evidence_digest": evidence_digest,
    })

    total_seconds = (
        ingestion_seconds + assessment_seconds
    )

    print(json.dumps({
        "profile": args.profile,
        "format": args.source_format,
        "events": args.events,
        "repetition": args.repetition,
        "instrumented": args.instrumented,
        "hash_seed": os.environ.get("PYTHONHASHSEED"),
        "source_bytes": len(source),
        "source_sha256": hashlib.sha256(
            source
        ).hexdigest(),
        "ingestion_seconds": ingestion_seconds,
        "assessment_seconds": assessment_seconds,
        "total_seconds": total_seconds,
        "events_per_second": (
            args.events / total_seconds
        ),
        "peak_rss_mib": peak_rss_mib,
        "candidate_occurrences": occurrences,
        "eligible_processing": intervals,
        "eligible_waiting": intervals,
        "events_digest": events_digest,
        "evidence_digest": evidence_digest,
        "assessment_digest": assessment_digest,
        "full_digest": full_digest,
        "instrumentation": dict(metrics),
    }, sort_keys=True), flush=True)


def run_worker(
    profile,
    source_format,
    events,
    repetition,
    instrumented=False,
):

    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--profile", profile,
        "--source-format", source_format,
        "--events", str(events),
        "--repetition", str(repetition),
    ]

    if instrumented:

        command.append("--instrumented")

    environment = {
        **os.environ,
        "PYTHONHASHSEED": str(repetition),
    }

    process = subprocess.run(
        command,
        env=environment,
        text=True,
        capture_output=True,
    )

    if process.returncode != 0:

        print(
            process.stdout,
            file=sys.stderr,
        )

        print(
            process.stderr,
            file=sys.stderr,
        )

        raise RuntimeError(
            f"Worker failed: {profile}/{source_format}/"
            f"{events}/{repetition}"
        )

    result = json.loads(process.stdout)

    print(
        json.dumps(result, sort_keys=True),
        flush=True,
    )


def run_experiment(smoke=False):

    for profile, sizes in PROFILES.items():

        selected_sizes = (
            sizes[:1]
            if smoke
            else sizes
        )

        for source_format in FORMATS:

            for events in selected_sizes:

                repetitions = (
                    (1,)
                    if smoke
                    else (1, 2, 3)
                )

                for repetition in repetitions:

                    run_worker(
                        profile,
                        source_format,
                        events,
                        repetition,
                    )

    if not smoke:

        for profile, sizes in PROFILES.items():

            for source_format in FORMATS:

                run_worker(
                    profile,
                    source_format,
                    sizes[-1],
                    4,
                    instrumented=True,
                )


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--worker",
        action="store_true",
    )

    parser.add_argument(
        "--smoke",
        action="store_true",
    )

    parser.add_argument(
        "--instrumented",
        action="store_true",
    )

    parser.add_argument(
        "--profile",
        choices=tuple(PROFILES),
    )

    parser.add_argument(
        "--source-format",
        choices=FORMATS,
    )

    parser.add_argument(
        "--events",
        type=int,
    )

    parser.add_argument(
        "--repetition",
        type=int,
        default=1,
    )

    args = parser.parse_args()

    if args.worker:

        worker(args)

    else:

        run_experiment(smoke=args.smoke)


if __name__ == "__main__":

    main()
