"""Orchestration tests for the controlled ingestion entry point.

Real deterministic readers and normalizers are used together
with synthetic trusted approval and authorization providers.
"""

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.ingestion.csv_reader import CsvReader
from core.ingestion.mapping_validator import (
    TrustedApprovalRecord,
)
from core.ingestion.source_reader import SourceReaderRegistry
from core.ingestion.xes_reader import XesReader
from core.models.common import Lifecycle, SourceFormat
from core.models.mapping import EventLogMapping
from core.models.mapping_revision import (
    FINGERPRINT_VERSION,
    revision_fingerprint,
    snapshot_mapping,
)
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)
from core.services.ingestion_service import (
    IngestionResult,
    IngestionService,
    IngestionStage,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples" / "event_logs"

AUTH_REF = "synthetic-ingestion-authorization-001"

QUALITY_REF = "synthetic-quality-001"


def payload(filename):

    return json.loads(
        (EXAMPLES / filename).read_text(
            encoding="utf-8"
        )
    )


def fixture_bytes(filename):

    return (EXAMPLES / filename).read_bytes()


def confirmed_mapping(
    source,
    *,
    source_format="csv",
    field_mapping=None,
    transformation_overrides=None,
):
    """Create synthetic confirmed mappings for boundary tests."""

    if source_format == "csv":

        data = payload(
            "confirmed_mapping.example.json"
        )

    else:

        data = payload(
            "xes_mapping.example.json"
        )

    digest = hashlib.sha256(source).hexdigest()

    data["input_sha256"] = digest

    if field_mapping is not None:

        data["field_mapping"] = field_mapping

    if transformation_overrides is not None:

        data["transformations"].update(
            transformation_overrides
        )

    data["approval"] = {
        "status": "confirmed",
        "mapping_id": data["mapping_id"],
        "mapping_version": data["mapping_version"],
        "input_sha256": digest,
        "actor_ref": "synthetic-reviewer",
        "confirmed_at": "2026-11-24T15:00:00Z",
        "approval_ref": "synthetic-approval-001",
    }

    return EventLogMapping.model_validate(data)


def trusted_record(mapping):

    snapshot = snapshot_mapping(mapping)

    return TrustedApprovalRecord(
        approval_ref=mapping.approval.approval_ref,
        mapping_id=mapping.mapping_id,
        mapping_version=mapping.mapping_version,
        input_sha256=mapping.input_sha256,
        fingerprint_version=FINGERPRINT_VERSION,
        revision_fingerprint=revision_fingerprint(
            snapshot
        ),
        actor_ref=mapping.approval.actor_ref,
        confirmed_at=mapping.approval.confirmed_at,
        status="active",
    )


class RecordingApprovalReader:

    def __init__(self, record, calls):

        self.record = record
        self.calls = calls

    def get_approval(self, approval_ref):

        self.calls.append("confirmation")

        if self.record is None:
            return None

        if approval_ref != self.record.approval_ref:
            return None

        return self.record


class RecordingAuthorizer:

    def __init__(
        self,
        calls,
        *,
        allowed=True,
        callback=None,
    ):

        self.calls = calls

        self.allowed = allowed

        self.callback = callback

        self.requests = []

    def is_authorized(self, request):

        self.calls.append("authorization")

        self.requests.append(request)

        if self.callback is not None:
            self.callback()

        return (
            self.allowed is True
            and request.authorization_ref == AUTH_REF
        )


class RecordingReader:

    def __init__(
        self,
        reader,
        calls,
        name,
    ):

        self.reader = reader
        self.calls = calls
        self.name = name
        self.inputs = []

    def read(
        self,
        source_bytes,
        *,
        csv_settings=None,
    ):

        self.calls.append(self.name)

        self.inputs.append(
            (source_bytes, csv_settings)
        )

        return self.reader.read(
            source_bytes,
            csv_settings=csv_settings,
        )


def setup_service(mapping):

    calls = []

    approvals = RecordingApprovalReader(
        trusted_record(mapping),
        calls,
    )

    authorizer = RecordingAuthorizer(calls)

    csv_reader = RecordingReader(
        CsvReader(),
        calls,
        "csv_reading",
    )

    xes_reader = RecordingReader(
        XesReader(),
        calls,
        "xes_reading",
    )

    registry = SourceReaderRegistry({
        SourceFormat.CSV: csv_reader,
        SourceFormat.XES: xes_reader,
    })

    service = IngestionService(
        approval_reader=approvals,
        authorizer=authorizer,
        source_readers=registry,
    )

    return (
        service,
        calls,
        approvals,
        authorizer,
        csv_reader,
        xes_reader,
    )


def run_ingestion(
    service,
    source,
    mapping,
    *,
    authorization_ref=AUTH_REF,
    quality_report_ref=QUALITY_REF,
):

    return service.ingest(
        source,
        mapping,
        authorization_ref=authorization_ref,
        quality_report_ref=quality_report_ref,
    )


def assert_failure(result, stage, code):

    assert not result.is_successful

    assert result.stage == stage

    assert result.canonical_log is None

    assert result.normalized_event_count == 0

    assert code in {
        issue.code
        for issue in result.diagnostics.errors
    }


# ---------------------------------------------------------
# Successful ingestion
# ---------------------------------------------------------


def test_original_csv_ingestion():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    (
        service,
        calls,
        _,
        authorizer,
        csv_reader,
        xes_reader,
    ) = setup_service(mapping)

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert result.is_successful

    assert result.stage == IngestionStage.COMPLETED

    assert result.source_event_count == 1

    assert result.normalized_event_count == 1

    assert result.diagnostics.issues == ()

    log = result.canonical_log

    expected = log.__class__.model_validate(
        payload("canonical_log.json")
    )

    assert log == expected

    assert calls == [
        "confirmation",
        "authorization",
        "csv_reading",
    ]

    assert csv_reader.inputs == [
        (
            source,
            mapping.transformations.csv,
        )
    ]

    assert xes_reader.inputs == []

    request = authorizer.requests[0]

    assert request.input_sha256 == (
        hashlib.sha256(source).hexdigest()
    )

    assert request.revision_fingerprint == (
        revision_fingerprint(
            snapshot_mapping(mapping)
        )
    )


def test_confirmed_xes_ingestion():

    source = fixture_bytes(
        "minimal_log.xes"
    )

    mapping = confirmed_mapping(
        source,
        source_format="xes",
    )

    service, calls, _, _, csv_reader, xes_reader = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert result.is_successful

    assert result.source_event_count == 2

    assert result.normalized_event_count == 2

    first, second = result.canonical_log.events

    assert first.case_id == second.case_id == "P001"

    assert first.lifecycle == Lifecycle.COMPLETE

    assert second.lifecycle == Lifecycle.COMPLETE

    assert (
        second.timestamp - first.timestamp
    ).total_seconds() == 4500

    assert calls == [
        "confirmation",
        "authorization",
        "xes_reading",
    ]

    assert csv_reader.inputs == []

    assert xes_reader.inputs == [
        (source, None)
    ]


def test_verified_csv_dialect_is_applied():

    source = (
        b"Order_ID;Operation;Recorded_At\n"
        b"0007;Cutting;2026-10-01T10:00:00+02:00\n"
    )

    mapping = confirmed_mapping(
        source,
        transformation_overrides={
            "csv": {
                "encoding": "utf-8",
                "delimiter": ";",
                "quotechar": '"',
                "header": True,
            }
        },
    )

    service, _, _, _, csv_reader, _ = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert result.is_successful

    assert result.canonical_log.events[0].case_id == "0007"

    assert csv_reader.inputs[0][1].delimiter == ";"


# ---------------------------------------------------------
# Confirmation boundary
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "status",
    ["proposed", "rejected"],
)
def test_unconfirmed_mapping_stops_pipeline(status):

    source = fixture_bytes(
        "mapping_source.csv"
    )

    confirmed = confirmed_mapping(source)

    service, calls, _, _, _, _ = (
        setup_service(confirmed)
    )

    data = confirmed.to_contract_dict()

    data["approval"] = {"status": status}

    mapping = EventLogMapping.model_validate(data)

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.CONFIRMATION,
        "MAPPING_NOT_CONFIRMED",
    )

    assert calls == []

    assert result.source_event_count is None


def test_changed_source_stops_pipeline():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, calls, _, _, _, _ = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source + b"\n",
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.CONFIRMATION,
        "SOURCE_HASH_MISMATCH",
    )

    assert calls == []


def test_modified_mapping_content_stops_pipeline():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, calls, _, _, _, _ = (
        setup_service(mapping)
    )

    data = mapping.to_contract_dict()

    data["field_mapping"]["activity"]["name"] = (
        "DifferentOperation"
    )

    modified = EventLogMapping.model_validate(data)

    result = run_ingestion(
        service,
        source,
        modified,
    )

    assert_failure(
        result,
        IngestionStage.CONFIRMATION,
        "REVISION_FINGERPRINT_MISMATCH",
    )

    assert calls == ["confirmation"]


def test_missing_trusted_approval_stops_pipeline():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, calls, approvals, _, _, _ = (
        setup_service(mapping)
    )

    approvals.record = None

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.CONFIRMATION,
        "TRUSTED_APPROVAL_NOT_FOUND",
    )

    assert calls == ["confirmation"]


def test_revoked_approval_is_rechecked():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, calls, approvals, _, _, _ = (
        setup_service(mapping)
    )

    first = run_ingestion(
        service,
        source,
        mapping,
    )

    assert first.is_successful

    approvals.record = approvals.record.model_copy(
        update={"status": "revoked"}
    )

    calls.clear()

    second = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        second,
        IngestionStage.CONFIRMATION,
        "TRUSTED_APPROVAL_INACTIVE",
    )

    assert calls == ["confirmation"]


# ---------------------------------------------------------
# Independent authorization boundary
# ---------------------------------------------------------


def test_confirmed_mapping_without_authorization():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, calls, _, authorizer, _, _ = (
        setup_service(mapping)
    )

    authorizer.allowed = False

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.AUTHORIZATION,
        "INGESTION_NOT_AUTHORIZED",
    )

    assert calls == [
        "confirmation",
        "authorization",
    ]

    assert result.source_event_count is None


def test_missing_authorization_reference():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, calls, _, _, _, _ = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source,
        mapping,
        authorization_ref="",
    )

    assert_failure(
        result,
        IngestionStage.AUTHORIZATION,
        "INGESTION_AUTHORIZATION_REFERENCE_REQUIRED",
    )

    assert calls == ["confirmation"]


def test_wrong_authorization_reference():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, calls, _, _, _, _ = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source,
        mapping,
        authorization_ref="different-reference",
    )

    assert_failure(
        result,
        IngestionStage.AUTHORIZATION,
        "INGESTION_NOT_AUTHORIZED",
    )

    assert calls == [
        "confirmation",
        "authorization",
    ]


def test_authorization_provider_exception():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, calls, _, authorizer, _, _ = (
        setup_service(mapping)
    )

    def fail():
        raise RuntimeError(
            "Synthetic authorization provider failure"
        )

    authorizer.callback = fail

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.AUTHORIZATION,
        "INGESTION_AUTHORIZATION_CHECK_FAILED",
    )

    assert calls == [
        "confirmation",
        "authorization",
    ]


def test_authorization_is_rechecked_on_second_ingestion():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, calls, _, authorizer, _, _ = (
        setup_service(mapping)
    )

    first = run_ingestion(
        service,
        source,
        mapping,
    )

    assert first.is_successful

    authorizer.allowed = False

    calls.clear()

    second = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        second,
        IngestionStage.AUTHORIZATION,
        "INGESTION_NOT_AUTHORIZED",
    )

    assert calls == [
        "confirmation",
        "authorization",
    ]


# ---------------------------------------------------------
# Verified snapshot isolation
# ---------------------------------------------------------


def test_original_mapping_mutation_does_not_change_execution():

    source = fixture_bytes(
        "minimal_log.xes"
    )

    mapping = confirmed_mapping(
        source,
        source_format="xes",
    )

    service, calls, _, authorizer, _, _ = (
        setup_service(mapping)
    )

    original_fingerprint = revision_fingerprint(
        snapshot_mapping(mapping)
    )

    def mutate_original_mapping():

        mapping.transformations.lifecycle_mapping[
            "complete"
        ] = Lifecycle.START

    authorizer.callback = mutate_original_mapping

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert result.is_successful

    assert mapping.transformations.lifecycle_mapping[
        "complete"
    ] == Lifecycle.START

    assert all(
        event.lifecycle == Lifecycle.COMPLETE
        for event in result.canonical_log.events
    )

    assert (
        authorizer.requests[0].revision_fingerprint
        == original_fingerprint
    )

    assert calls == [
        "confirmation",
        "authorization",
        "xes_reading",
    ]


# ---------------------------------------------------------
# Source reading and atomic normalization
# ---------------------------------------------------------


def test_invalid_csv_stops_before_normalization():

    source = (
        b"Order_ID,Operation,Operation\n"
        b"0007,Cutting,Welding\n"
    )

    mapping = confirmed_mapping(source)

    service, calls, _, _, _, _ = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.SOURCE_READING,
        "CSV_DUPLICATE_HEADER",
    )

    assert result.source_event_count is None

    assert calls == [
        "confirmation",
        "authorization",
        "csv_reading",
    ]


def test_incompatible_mapping_stops_normalization():

    source = (
        b"Order_ID,Operation\n"
        b"0007,Cutting\n"
    )

    mapping = confirmed_mapping(source)

    service, calls, _, _, _, _ = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.NORMALIZATION,
        "SOURCE_SELECTOR_UNAVAILABLE",
    )

    assert result.source_event_count == 1

    assert calls == [
        "confirmation",
        "authorization",
        "csv_reading",
    ]


def test_invalid_mandatory_record_rejects_complete_log():

    source = (
        b"Order_ID,Operation,Recorded_At\n"
        b"0007,Cutting,2026-10-01T08:00:00Z\n"
        b",Welding,2026-10-01T09:00:00Z\n"
    )

    mapping = confirmed_mapping(source)

    service, _, _, _, _, _ = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.NORMALIZATION,
        "SOURCE_VALUE_MISSING",
    )

    assert result.source_event_count == 2

    assert result.canonical_log is None


def test_empty_source_preserves_reader_warning():

    source = (
        b"Order_ID,Operation,Recorded_At\n"
    )

    mapping = confirmed_mapping(source)

    service, _, _, _, _, _ = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.NORMALIZATION,
        "SOURCE_HAS_NO_EVENTS",
    )

    assert result.source_event_count == 0

    assert "EMPTY_SOURCE" in {
        issue.code
        for issue in result.diagnostics.warnings
    }


def test_success_preserves_reader_and_normalizer_warnings():

    source = (
        b"<log>"
        b'<classifier name="Activity" keys="concept:name"/>'
        b"<trace>"
        b'<string key="concept:name" value="P001"/>'
        b"<event>"
        b'<string key="concept:name" value="Cutting"/>'
        b'<date key="time:timestamp" '
        b'value="2026-10-01T08:00:00Z"/>'
        b"</event>"
        b"</trace>"
        b"</log>"
    )

    mapping = confirmed_mapping(
        source,
        source_format="xes",
    )

    service, _, _, _, _, _ = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert result.is_successful

    assert result.normalized_event_count == 1

    assert {
        "XES_CLASSIFIERS_NOT_APPLIED",
        "SOURCE_SELECTOR_UNAVAILABLE",
        "SOURCE_ATTRIBUTE_MISSING",
    }.issubset({
        issue.code
        for issue in result.diagnostics.warnings
    })


def test_missing_quality_reference_rejects_result():

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, _, _, _, _, _ = (
        setup_service(mapping)
    )

    result = run_ingestion(
        service,
        source,
        mapping,
        quality_report_ref="",
    )

    assert_failure(
        result,
        IngestionStage.NORMALIZATION,
        "QUALITY_REPORT_REFERENCE_REQUIRED",
    )


# ---------------------------------------------------------
# Result invariants
# ---------------------------------------------------------


def test_completed_result_requires_log():

    with pytest.raises(ValidationError):

        IngestionResult(
            stage=IngestionStage.COMPLETED,
            diagnostics=ValidationResult(),
        )


def test_rejected_result_requires_error():

    with pytest.raises(ValidationError):

        IngestionResult(
            stage=IngestionStage.AUTHORIZATION,
            diagnostics=ValidationResult(),
        )


def test_normalization_failure_requires_known_count():

    with pytest.raises(ValidationError):

        IngestionResult(
            stage=IngestionStage.NORMALIZATION,
            diagnostics=ValidationResult(
                issues=[
                    ValidationIssue(
                        code="TEST_ERROR",
                        message="Synthetic failure.",
                    )
                ]
            ),
        )


def test_early_failure_cannot_declare_source_count():

    with pytest.raises(ValidationError):

        IngestionResult(
            stage=IngestionStage.CONFIRMATION,
            source_event_count=1,
            diagnostics=ValidationResult(
                issues=[
                    ValidationIssue(
                        code="TEST_ERROR",
                        message="Synthetic failure.",
                    )
                ]
            ),
        )


@pytest.mark.parametrize(
    "condition",
    [
        "wrong_count",
        "blocking_error",
        "rejected_with_log",
    ],
)
def test_inconsistent_result_is_rejected(condition):

    source = fixture_bytes(
        "mapping_source.csv"
    )

    mapping = confirmed_mapping(source)

    service, _, _, _, _, _ = (
        setup_service(mapping)
    )

    valid = run_ingestion(
        service,
        source,
        mapping,
    )

    data = valid.model_dump(mode="python")

    if condition == "wrong_count":

        data["source_event_count"] = 2

    elif condition == "blocking_error":

        data["diagnostics"] = ValidationResult(
            issues=[
                ValidationIssue(
                    code="TEST_ERROR",
                    message="Synthetic failure.",
                )
            ]
        )

    else:

        data["stage"] = IngestionStage.NORMALIZATION

    with pytest.raises(ValidationError):

        IngestionResult.model_validate(data)


# ---------------------------------------------------------
# Defensive hardening — WP-M2-03.8b.1
# ---------------------------------------------------------


def setup_bounded_service(mapping, max_source_bytes):

    (
        _,
        calls,
        approvals,
        authorizer,
        csv_reader,
        xes_reader,
    ) = setup_service(mapping)

    service = IngestionService(
        approval_reader=approvals,
        authorizer=authorizer,
        source_readers=SourceReaderRegistry({
            SourceFormat.CSV: csv_reader,
            SourceFormat.XES: xes_reader,
        }),
        max_source_bytes=max_source_bytes,
    )

    return service, calls


@pytest.mark.parametrize(
    "invalid_source",
    [
        None,
        "not bytes",
        bytearray(b"example"),
        123,
    ],
)
def test_invalid_input_rejected_before_confirmation(
    invalid_source,
    monkeypatch,
):

    source = fixture_bytes("mapping_source.csv")

    mapping = confirmed_mapping(source)

    service, calls, _, _, _, _ = setup_service(mapping)

    def unexpected_verification(*args, **kwargs):

        pytest.fail(
            "Mapping verification must not be invoked"
        )

    monkeypatch.setattr(
        service._mapping_validator,
        "validate",
        unexpected_verification,
    )

    result = run_ingestion(
        service,
        invalid_source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.INPUT_VALIDATION,
        "INVALID_SOURCE_BYTES",
    )

    assert result.source_event_count is None

    assert calls == []


def test_empty_input_rejected_before_confirmation(
    monkeypatch,
):

    source = fixture_bytes("mapping_source.csv")

    mapping = confirmed_mapping(source)

    service, calls, _, _, _, _ = setup_service(mapping)

    def unexpected_verification(*args, **kwargs):

        pytest.fail(
            "Mapping verification must not be invoked"
        )

    monkeypatch.setattr(
        service._mapping_validator,
        "validate",
        unexpected_verification,
    )

    result = run_ingestion(
        service,
        b"",
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.INPUT_VALIDATION,
        "EMPTY_SOURCE_BYTES",
    )

    assert calls == []


def test_oversized_input_rejected_before_confirmation(
    monkeypatch,
):

    source = fixture_bytes("mapping_source.csv")

    mapping = confirmed_mapping(source)

    service, calls = setup_bounded_service(
        mapping,
        max_source_bytes=len(source) - 1,
    )

    def unexpected_verification(*args, **kwargs):

        pytest.fail(
            "Oversized input must not reach hashing "
            "or mapping verification"
        )

    monkeypatch.setattr(
        service._mapping_validator,
        "validate",
        unexpected_verification,
    )

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.INPUT_VALIDATION,
        "SOURCE_SIZE_LIMIT_EXCEEDED",
    )

    assert result.source_event_count is None

    assert calls == []


def test_exact_input_size_limit_is_accepted():

    source = fixture_bytes("mapping_source.csv")

    mapping = confirmed_mapping(source)

    service, calls = setup_bounded_service(
        mapping,
        max_source_bytes=len(source),
    )

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert result.is_successful

    assert calls == [
        "confirmation",
        "authorization",
        "csv_reading",
    ]


@pytest.mark.parametrize(
    "limit",
    [0, -1, True, 1.5, None],
)
def test_invalid_service_byte_limit(limit):

    source = fixture_bytes("mapping_source.csv")

    mapping = confirmed_mapping(source)

    with pytest.raises(ValueError):

        setup_bounded_service(
            mapping,
            max_source_bytes=limit,
        )


def test_unexpected_reader_error_is_distinguished(
    monkeypatch,
):

    source = fixture_bytes("mapping_source.csv")

    mapping = confirmed_mapping(source)

    (
        service,
        calls,
        _,
        _,
        csv_reader,
        _,
    ) = setup_service(mapping)

    def failing_reader(*args, **kwargs):

        raise RuntimeError(
            "Synthetic sensitive implementation details"
        )

    monkeypatch.setattr(
        csv_reader.reader,
        "read",
        failing_reader,
    )

    result = run_ingestion(
        service,
        source,
        mapping,
    )

    assert_failure(
        result,
        IngestionStage.SOURCE_READING,
        "SOURCE_READER_INTERNAL_ERROR",
    )

    assert (
        "Synthetic sensitive implementation details"
        not in result.model_dump_json()
    )

    assert result.source_event_count is None

    assert calls == [
        "confirmation",
        "authorization",
        "csv_reading",
    ]


def test_memory_error_is_not_classified_as_input_failure(
    monkeypatch,
):

    source = fixture_bytes("mapping_source.csv")

    mapping = confirmed_mapping(source)

    (
        service,
        _,
        _,
        _,
        csv_reader,
        _,
    ) = setup_service(mapping)

    def exhausted_reader(*args, **kwargs):

        raise MemoryError("Synthetic memory exhaustion")

    monkeypatch.setattr(
        csv_reader.reader,
        "read",
        exhausted_reader,
    )

    with pytest.raises(MemoryError):

        run_ingestion(
            service,
            source,
            mapping,
        )
