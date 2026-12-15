"""WP-M2-03 ingestion acceptance tests against M1 VC-01--VC-20.

The real ingestion pipeline is exercised with original fixtures
and synthetic trusted providers.

Temporal differences calculated in these tests are independent
oracles, not implemented mining or capability-assessment results.
"""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from core.ingestion.csv_reader import CsvReader
from core.ingestion.mapping_validator import TrustedApprovalRecord
from core.ingestion.source_reader import SourceReaderRegistry
from core.ingestion.xes_reader import XesReader

from core.models.common import Lifecycle, SourceFormat
from core.models.event_log import CanonicalEventLog
from core.models.mapping import EventLogMapping
from core.models.mapping_revision import (
    FINGERPRINT_VERSION,
    revision_fingerprint,
    snapshot_mapping,
)

from core.services.ingestion_authorization import (
    IngestionAuthorizationRequest,
)
from core.services.ingestion_service import (
    IngestionService,
    IngestionStage,
)


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "event_logs"

AUTH_REF = "synthetic-acceptance-authorization"
APPROVAL_REF = "synthetic-acceptance-approval"
QUALITY_REF = "synthetic-acceptance-quality"

ENRICHED_FIELDS = (
    "activity_instance_id",
    "resource_id",
    "start_timestamp",
    "queue_entry",
)

LIFECYCLE_MAPPING = {
    "queue_entry": "queue_entry",
    "start": "start",
    "complete": "complete",
}


def fixture_bytes(filename):
    return (EXAMPLES / filename).read_bytes()


def json_payload(filename):
    return json.loads(
        (EXAMPLES / filename).read_text(encoding="utf-8")
    )


def utc(value):
    return datetime.fromisoformat(value)


def make_mapping(
    source,
    *,
    original_selectors=False,
    source_format="csv",
    optional_fields=(),
    semantics="completion",
    source_timezone=None,
    lifecycle_mapping=None,
):
    """Build an explicitly declared synthetic mapping revision."""

    filename = (
        "confirmed_mapping.example.json"
        if source_format == "csv"
        else "xes_mapping.example.json"
    )

    data = json_payload(filename)

    digest = hashlib.sha256(source).hexdigest()

    data["input_sha256"] = digest
    data["source_timezone"] = source_timezone
    data["timestamp_semantics"] = semantics

    if source_format == "csv" and not original_selectors:

        data["field_mapping"] = {
            field: {
                "scope": "csv_column",
                "name": field,
            }
            for field in (
                "case_id",
                "activity",
                "timestamp",
                *optional_fields,
            )
        }

    if lifecycle_mapping is not None:

        data["transformations"]["lifecycle_mapping"] = (
            lifecycle_mapping
        )

    data["approval"] = {
        "status": "confirmed",
        "mapping_id": data["mapping_id"],
        "mapping_version": data["mapping_version"],
        "input_sha256": digest,
        "actor_ref": "synthetic-acceptance-reviewer",
        "confirmed_at": "2026-11-24T15:00:00Z",
        "approval_ref": APPROVAL_REF,
    }

    return EventLogMapping.model_validate(data)


class ExactApprovalReader:

    def __init__(self, record):
        self.record = record

    def get_approval(self, approval_ref):

        if approval_ref == self.record.approval_ref:
            return self.record

        return None


class ExactAuthorizer:

    def __init__(self, expected_request):
        self.expected_request = expected_request

    def is_authorized(self, request):
        return request == self.expected_request


def reader_registry():

    return SourceReaderRegistry({
        SourceFormat.CSV: CsvReader(),
        SourceFormat.XES: XesReader(),
    })


def make_service(mapping):
    """Establish controlled approval and authorization test evidence."""

    fingerprint = revision_fingerprint(
        snapshot_mapping(mapping)
    )

    approval = TrustedApprovalRecord(
        approval_ref=mapping.approval.approval_ref,
        mapping_id=mapping.mapping_id,
        mapping_version=mapping.mapping_version,
        input_sha256=mapping.input_sha256,
        fingerprint_version=FINGERPRINT_VERSION,
        revision_fingerprint=fingerprint,
        actor_ref=mapping.approval.actor_ref,
        confirmed_at=mapping.approval.confirmed_at,
        status="active",
    )

    request = IngestionAuthorizationRequest(
        authorization_ref=AUTH_REF,
        input_sha256=mapping.input_sha256.lower(),
        source_format=mapping.source_format,
        mapping_id=mapping.mapping_id,
        mapping_version=mapping.mapping_version,
        fingerprint_version=FINGERPRINT_VERSION,
        revision_fingerprint=fingerprint,
        approval_ref=mapping.approval.approval_ref,
    )

    return IngestionService(
        approval_reader=ExactApprovalReader(approval),
        authorizer=ExactAuthorizer(request),
        source_readers=reader_registry(),
    )


def ingest(service, source, mapping, **overrides):

    return service.ingest(
        source,
        mapping,
        authorization_ref=overrides.get(
            "authorization_ref", AUTH_REF
        ),
        quality_report_ref=QUALITY_REF,
    )


def run_fixture(filename, **mapping_options):

    source = fixture_bytes(filename)

    mapping = make_mapping(
        source,
        **mapping_options,
    )

    service = make_service(mapping)

    result = ingest(
        service,
        source,
        mapping,
    )

    return result, source, mapping


def warnings(result):

    return {
        issue.code
        for issue in result.diagnostics.warnings
    }


def errors(result):

    return {
        issue.code
        for issue in result.diagnostics.errors
    }


def assert_accepted(result, source, mapping, count):

    assert result.is_successful, result.diagnostics
    assert result.stage == IngestionStage.COMPLETED
    assert result.source_event_count == count
    assert result.normalized_event_count == count

    log = result.canonical_log

    assert log is not None

    assert log.metadata.input_sha256 == (
        hashlib.sha256(source).hexdigest()
    )

    assert log.metadata.mapping_id == mapping.mapping_id
    assert log.metadata.mapping_version == mapping.mapping_version
    assert log.metadata.source_format == mapping.source_format
    assert log.metadata.case_notion == mapping.case_notion

    assert log.metadata.timestamp_semantics == (
        mapping.timestamp_semantics
    )

    assert log.metadata.normalized_timezone == "UTC"
    assert log.metadata.quality_report_ref == QUALITY_REF

    assert sorted(
        event.source_event_index
        for event in log.events
    ) == list(range(count))

    assert all(
        event.timestamp.tzinfo is timezone.utc
        for event in log.events
    )

    schema = json.loads(
        (
            ROOT / "schemas" / "canonical_event_log.schema.json"
        ).read_text(encoding="utf-8")
    )

    wire_payload = log.model_dump(
        mode="json",
        exclude_unset=True,
    )

    Draft202012Validator(
        schema,
        format_checker=FormatChecker(),
    ).validate(wire_payload)

    # Round-trip through the canonical wire representation.
    assert CanonicalEventLog.model_validate(wire_payload) == log

    return log.events


def assert_rejected(result, stage, code):

    assert not result.is_successful
    assert result.stage == stage
    assert result.canonical_log is None
    assert result.normalized_event_count == 0
    assert code in errors(result)


# ------------------------------------------------------------
# VC-01: completion-only observations
# ------------------------------------------------------------


def test_vc01_completion_only():

    result, source, mapping = run_fixture(
        "completion_only.csv"
    )

    events = assert_accepted(
        result, source, mapping, 4
    )

    assert [event.activity for event in events] == [
        "Cutting",
        "CNC Milling",
        "Welding",
        "Quality Control",
    ]

    assert {event.case_id for event in events} == {"P001"}

    assert all(
        event.start_timestamp is None
        and event.queue_entry is None
        and event.resource_id is None
        and event.lifecycle is None
        for event in events
    )

    # Independent arithmetic oracle, not the mining engine.
    gaps = [
        (second.timestamp - first.timestamp).total_seconds()
        for first, second in zip(events, events[1:])
    ]

    assert gaps == [1800, 2700, 900]

    assert (
        events[-1].timestamp - events[0].timestamp
    ).total_seconds() == 5400


# ------------------------------------------------------------
# VC-02: enriched temporal observations
# ------------------------------------------------------------


def test_vc02_enriched_endpoints():

    result, source, mapping = run_fixture(
        "complete_temporal_log.csv",
        optional_fields=ENRICHED_FIELDS,
    )

    event, = assert_accepted(
        result, source, mapping, 1
    )

    assert event.activity_instance_id == "W01"
    assert event.resource_id == "Welder-1"

    assert event.timestamp == utc("2026-10-01T09:15:00Z")
    assert event.start_timestamp == utc("2026-10-01T09:00:00Z")
    assert event.queue_entry == utc("2026-10-01T08:50:00Z")

    # Independent arithmetic oracles.
    assert (
        event.timestamp - event.start_timestamp
    ).total_seconds() == 900

    assert (
        event.start_timestamp - event.queue_entry
    ).total_seconds() == 600


# ------------------------------------------------------------
# VC-03: preserve observed lifecycle events
# ------------------------------------------------------------


def test_vc03_paired_lifecycle_observations():

    result, source, mapping = run_fixture(
        "paired_lifecycle.csv",
        optional_fields=("activity_instance_id", "lifecycle"),
        semantics="lifecycle",
        lifecycle_mapping=LIFECYCLE_MAPPING,
    )

    events = assert_accepted(
        result, source, mapping, 3
    )

    assert [event.lifecycle for event in events] == [
        Lifecycle.QUEUE_ENTRY,
        Lifecycle.START,
        Lifecycle.COMPLETE,
    ]

    assert {
        event.activity_instance_id for event in events
    } == {"W01"}

    assert all(
        event.start_timestamp is None
        and event.queue_entry is None
        for event in events
    )

    # The ingestion service must not collapse three
    # observations into an inferred completed occurrence.


# ------------------------------------------------------------
# VC-04: XES offsets and trace/event scopes
# ------------------------------------------------------------


def test_vc04_xes_normalization():

    result, source, mapping = run_fixture(
        "minimal_log.xes",
        source_format="xes",
    )

    first, second = assert_accepted(
        result, source, mapping, 2
    )

    assert first.case_id == second.case_id == "P001"
    assert first.activity == "Cutting"
    assert second.activity == "Welding"

    assert first.lifecycle == Lifecycle.COMPLETE
    assert second.lifecycle == Lifecycle.COMPLETE

    assert first.timestamp == utc("2026-10-01T08:00:00Z")
    assert second.timestamp == utc("2026-10-01T09:15:00Z")

    assert (
        second.timestamp - first.timestamp
    ).total_seconds() == 4500


# ------------------------------------------------------------
# VC-05 and VC-06: mandatory validation
# ------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "code", "count"),
    [
        ("vc05_empty.csv", "SOURCE_HAS_NO_EVENTS", 0),
        ("vc05_missing_column.csv", "SOURCE_SELECTOR_UNAVAILABLE", 1),
        ("vc06_null_case.csv", "SOURCE_VALUE_MISSING", 1),
        ("vc06_blank_activity.csv", "SOURCE_VALUE_MISSING", 1),
        ("vc06_invalid_timestamp.csv", "TIMESTAMP_INVALID_FORMAT", 1),
    ],
)
def test_vc05_vc06_blocking_validation(filename, code, count):

    result, _, _ = run_fixture(
        f"validation/{filename}"
    )

    assert_rejected(
        result,
        IngestionStage.NORMALIZATION,
        code,
    )

    assert result.source_event_count == count


# ------------------------------------------------------------
# VC-07: explicit timezone and DST requirements
# ------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "zone", "code"),
    [
        (
            "vc07_naive.csv",
            None,
            "SOURCE_TIMEZONE_REQUIRED",
        ),
        (
            "vc07_dst_ambiguous.csv",
            "Europe/Rome",
            "TIMESTAMP_AMBIGUOUS_LOCAL_TIME",
        ),
        (
            "vc07_dst_nonexistent.csv",
            "Europe/Rome",
            "TIMESTAMP_NONEXISTENT_LOCAL_TIME",
        ),
    ],
)
def test_vc07_timezone_failures(filename, zone, code):

    result, _, _ = run_fixture(
        f"validation/{filename}",
        source_timezone=zone,
    )

    assert_rejected(
        result,
        IngestionStage.NORMALIZATION,
        code,
    )


def test_vc07_declared_timezone_resolves_naive_timestamp():

    result, source, mapping = run_fixture(
        "validation/vc07_naive.csv",
        source_timezone="Europe/Rome",
    )

    event, = assert_accepted(
        result, source, mapping, 1
    )

    assert event.timestamp == utc(
        "2026-10-01T08:00:00Z"
    )


# ------------------------------------------------------------
# VC-08: equivalent source instants
# ------------------------------------------------------------


def test_vc08_equal_instants():

    result, source, mapping = run_fixture(
        "validation/vc08_offsets.csv"
    )

    first, second = assert_accepted(
        result, source, mapping, 2
    )

    assert first.timestamp == second.timestamp

    assert first.timestamp == utc(
        "2026-10-01T08:00:00Z"
    )

    assert "TIMESTAMP_ORDER_AMBIGUITY" in warnings(result)


# ------------------------------------------------------------
# VC-09 and VC-10: preserve contradictory endpoints
# ------------------------------------------------------------


def test_vc09_queue_after_start():

    result, source, mapping = run_fixture(
        "validation/vc09_queue_after_start.csv",
        optional_fields=ENRICHED_FIELDS,
    )

    event, = assert_accepted(
        result, source, mapping, 1
    )

    assert event.queue_entry > event.start_timestamp
    assert event.timestamp > event.start_timestamp

    # No correction, clipping or deletion.


def test_vc10_completion_before_start():

    result, source, mapping = run_fixture(
        "validation/vc10_completion_before_start.csv",
        optional_fields=ENRICHED_FIELDS,
    )

    event, = assert_accepted(
        result, source, mapping, 1
    )

    assert event.timestamp < event.start_timestamp
    assert event.queue_entry is not None

    # Admissibility of dependent metrics is assessed in WP-M2-04.


# ------------------------------------------------------------
# VC-11: deterministic ties
# ------------------------------------------------------------


def test_vc11_technical_order():

    result, source, mapping = run_fixture(
        "validation/vc11_ties.csv"
    )

    events = assert_accepted(
        result, source, mapping, 2
    )

    assert [event.source_event_index for event in events] == [
        0, 1
    ]

    assert [event.activity for event in events] == [
        "Welding", "Cutting"
    ]

    assert "TIMESTAMP_ORDER_AMBIGUITY" in warnings(result)


# ------------------------------------------------------------
# VC-12: potential duplicates and authoritative identity
# ------------------------------------------------------------


def test_vc12_potential_duplicates_preserved():

    result, source, mapping = run_fixture(
        "validation/vc12_potential_duplicates.csv"
    )

    assert_accepted(result, source, mapping, 2)

    assert "POTENTIAL_DUPLICATE_OBSERVATION" in warnings(result)


def test_vc12_duplicate_event_id_rejected():

    result, _, _ = run_fixture(
        "validation/vc12_duplicate_event_id.csv",
        optional_fields=("event_id",),
    )

    assert_rejected(
        result,
        IngestionStage.NORMALIZATION,
        "DUPLICATE_EVENT_ID",
    )


# ------------------------------------------------------------
# VC-13: no guessed lifecycle pairing
# ------------------------------------------------------------


def test_vc13_ambiguous_lifecycle_preserved():

    result, source, mapping = run_fixture(
        "validation/vc13_ambiguous_lifecycle.csv",
        optional_fields=("lifecycle",),
        semantics="lifecycle",
        lifecycle_mapping=LIFECYCLE_MAPPING,
    )

    events = assert_accepted(
        result, source, mapping, 3
    )

    assert [event.lifecycle for event in events] == [
        Lifecycle.START,
        Lifecycle.START,
        Lifecycle.COMPLETE,
    ]

    assert all(
        event.activity_instance_id is None
        and event.start_timestamp is None
        for event in events
    )


# ------------------------------------------------------------
# VC-14: unknown temporal semantics
# ------------------------------------------------------------


def test_vc14_unknown_semantics_preserved():

    result, source, mapping = run_fixture(
        "validation/vc14_unknown.csv",
        semantics="unknown",
    )

    events = assert_accepted(
        result, source, mapping, 2
    )

    assert result.canonical_log.metadata.timestamp_semantics == (
        "unknown"
    )

    assert all(
        event.lifecycle is None
        for event in events
    )


# ------------------------------------------------------------
# VC-15: partial queue evidence
# ------------------------------------------------------------


def test_vc15_partial_wait_endpoints():

    result, source, mapping = run_fixture(
        "validation/vc15_partial_wait.csv",
        optional_fields=ENRICHED_FIELDS,
    )

    events = assert_accepted(
        result, source, mapping, 2
    )

    assert all(
        event.start_timestamp is not None
        for event in events
    )

    assert sum(
        event.queue_entry is not None
        for event in events
    ) == 1

    assert "SOURCE_VALUE_MISSING" in warnings(result)

    # This is endpoint availability, not yet capability coverage.


# ------------------------------------------------------------
# VC-16: confirmation and authorization boundaries
# ------------------------------------------------------------


@pytest.mark.parametrize(
    "status",
    ["proposed", "rejected"],
)
def test_vc16_unconfirmed_mapping(status):

    source = fixture_bytes("mapping_source.csv")

    mapping = make_mapping(
        source,
        original_selectors=True,
    )

    service = make_service(mapping)

    data = mapping.to_contract_dict()
    data["approval"] = {"status": status}

    unconfirmed = EventLogMapping.model_validate(data)

    result = ingest(service, source, unconfirmed)

    assert_rejected(
        result,
        IngestionStage.CONFIRMATION,
        "MAPPING_NOT_CONFIRMED",
    )


def test_vc16_stale_revision():

    source = fixture_bytes("mapping_source.csv")

    mapping = make_mapping(
        source,
        original_selectors=True,
    )

    service = make_service(mapping)

    data = mapping.to_contract_dict()

    data["mapping_version"] += 1
    data["approval"]["mapping_version"] += 1

    revised = EventLogMapping.model_validate(data)

    result = ingest(service, source, revised)

    assert_rejected(
        result,
        IngestionStage.CONFIRMATION,
        "TRUSTED_APPROVAL_REFERENCE_MISMATCH",
    )


def test_vc16_modified_mapping_content():

    source = fixture_bytes("mapping_source.csv")

    mapping = make_mapping(
        source,
        original_selectors=True,
    )

    service = make_service(mapping)

    data = mapping.to_contract_dict()

    data["field_mapping"]["activity"]["name"] = (
        "ModifiedSelector"
    )

    modified = EventLogMapping.model_validate(data)

    result = ingest(service, source, modified)

    assert_rejected(
        result,
        IngestionStage.CONFIRMATION,
        "REVISION_FINGERPRINT_MISMATCH",
    )


def test_vc16_source_hash_mismatch():

    source = fixture_bytes("mapping_source.csv")

    mapping = make_mapping(
        source,
        original_selectors=True,
    )

    result = ingest(
        make_service(mapping),
        source + b"\n",
        mapping,
    )

    assert_rejected(
        result,
        IngestionStage.CONFIRMATION,
        "SOURCE_HASH_MISMATCH",
    )


def test_vc16_independent_authorization():

    source = fixture_bytes("mapping_source.csv")

    mapping = make_mapping(
        source,
        original_selectors=True,
    )

    result = ingest(
        make_service(mapping),
        source,
        mapping,
        authorization_ref="unrecognized-reference",
    )

    assert_rejected(
        result,
        IngestionStage.AUTHORIZATION,
        "INGESTION_NOT_AUTHORIZED",
    )


# ------------------------------------------------------------
# VC-17: preserve significant identifier representation
# ------------------------------------------------------------


def test_vc17_identifier_preservation():

    result, source, mapping = run_fixture(
        "mapping_source.csv",
        original_selectors=True,
    )

    event, = assert_accepted(
        result, source, mapping, 1
    )

    assert event.case_id == "0007"

    assert event.timestamp == utc(
        "2026-10-01T08:00:00Z"
    )


# ------------------------------------------------------------
# VC-18: native OCEL outside the supported contract
# ------------------------------------------------------------


def test_vc18_ocel_not_supported_by_reader_registry():

    result = reader_registry().read(
        b'{"events": {}, "objects": {}}',
        "ocel",
    )

    assert not result.is_readable
    assert result.raw_log is None

    assert {
        issue.code
        for issue in result.diagnostics.errors
    } == {"UNSUPPORTED_SOURCE_FORMAT"}


def test_vc18_ocel_not_supported_by_mapping_contract():

    data = json_payload(
        "confirmed_mapping.example.json"
    )

    data["source_format"] = "ocel"

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(data)


# ------------------------------------------------------------
# VC-19: zero waiting evidence
# ------------------------------------------------------------


def test_vc19_equal_queue_and_start_endpoints():

    result, source, mapping = run_fixture(
        "validation/vc19_zero_wait.csv",
        optional_fields=ENRICHED_FIELDS,
    )

    event, = assert_accepted(
        result, source, mapping, 1
    )

    assert event.queue_entry is not None
    assert event.start_timestamp is not None

    assert event.queue_entry == event.start_timestamp

    assert (
        event.start_timestamp - event.queue_entry
    ).total_seconds() == 0


# ------------------------------------------------------------
# VC-20: canonical case boundaries
# ------------------------------------------------------------


def test_vc20_case_boundaries():

    result, source, mapping = run_fixture(
        "validation/vc20_case_boundaries.csv"
    )

    events = assert_accepted(
        result, source, mapping, 4
    )

    assert [event.source_event_index for event in events] == [
        0, 2, 1, 3
    ]

    assert [event.case_id for event in events] == [
        "P001", "P001", "P002", "P002"
    ]

    # Independent case-local oracle, not production DFG logic.
    observed_gaps = [
        (second.timestamp - first.timestamp).total_seconds()
        for first, second in zip(events, events[1:])
        if first.case_id == second.case_id
    ]

    assert observed_gaps == [3600, 4440]


# ------------------------------------------------------------
# Cross-cutting reproducibility
# ------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "options"),
    [
        (
            "completion_only.csv",
            {},
        ),
        (
            "complete_temporal_log.csv",
            {"optional_fields": ENRICHED_FIELDS},
        ),
        (
            "minimal_log.xes",
            {"source_format": "xes"},
        ),
    ],
)
def test_repeated_ingestion_is_deterministic(filename, options):

    source = fixture_bytes(filename)

    mapping = make_mapping(
        source,
        **options,
    )

    service = make_service(mapping)

    first = ingest(service, source, mapping)
    second = ingest(service, source, mapping)

    assert first.is_successful
    assert second.is_successful

    assert first == second

    assert first.model_dump_json(
        exclude_unset=True
    ) == second.model_dump_json(
        exclude_unset=True
    )
