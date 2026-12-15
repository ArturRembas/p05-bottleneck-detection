"""Integration tests for verified mapping context propagation."""

from pathlib import Path
import runpy

import pytest

from pydantic import ValidationError

from core.models.common import Lifecycle

from core.models.mapping import EventLogMapping

from core.models.mapping_context import (
    canonical_log_sha256,
)

from core.models.mapping_revision import (
    revision_fingerprint,
    snapshot_mapping,
)

from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)

from core.services import ingestion_service as service_module

from core.services.ingestion_service import (
    IngestionResult,
    IngestionStage,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples/event_logs"


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests/integration/test_ingestion_acceptance.py"
        )
    )


def execute(
    helpers,
    service,
    source,
    mapping,
    **overrides,
):

    options = {
        "authorization_ref": helpers["AUTH_REF"],
        "quality_report_ref": helpers["QUALITY_REF"],
    }

    options.update(overrides)

    return service.ingest(
        source,
        mapping,
        **options,
    )


@pytest.fixture
def successful_result(helpers):

    source = (
        EXAMPLES / "completion_only.csv"
    ).read_bytes()

    mapping = helpers["make_mapping"](source)

    service = helpers["make_service"](mapping)

    result = execute(
        helpers,
        service,
        source,
        mapping,
    )

    assert result.is_successful

    assert result.mapping_context is not None

    return result


# ---------------------------------------------------------
# Successful ingestion
# ---------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "source_format"),
    [
        ("completion_only.csv", "csv"),
        ("minimal_log.xes", "xes"),
    ],
)
def test_successful_ingestion_returns_bound_context(
    helpers,
    filename,
    source_format,
):

    source = (EXAMPLES / filename).read_bytes()

    mapping = helpers["make_mapping"](
        source,
        source_format=source_format,
    )

    service = helpers["make_service"](mapping)

    result = execute(
        helpers,
        service,
        source,
        mapping,
    )

    assert result.is_successful

    context = result.mapping_context

    assert context is not None

    assert context.source_format == source_format

    assert context.mapping_id == mapping.mapping_id

    assert context.mapping_version == mapping.mapping_version

    assert context.approval_ref == (
        mapping.approval.approval_ref
    )

    assert context.revision_fingerprint == (
        revision_fingerprint(
            snapshot_mapping(mapping)
        )
    )

    assert context.canonical_log_sha256 == (
        canonical_log_sha256(result.canonical_log)
    )

    context.assert_matches_log(result.canonical_log)


def test_context_uses_verified_snapshot_not_caller_mapping(
    helpers,
    monkeypatch,
):

    source = (
        EXAMPLES / "completion_only.csv"
    ).read_bytes()

    initial = helpers["make_mapping"](source)

    payload = initial.to_contract_dict()

    payload["transformations"].update({
        "correlation_rule": "case_activity_instance",
        "resource_role": "machine",
        "lifecycle_mapping": {
            "complete": "complete",
        },
    })

    mapping = EventLogMapping.model_validate(payload)

    expected_fingerprint = revision_fingerprint(
        snapshot_mapping(mapping)
    )

    service = helpers["make_service"](mapping)

    original_authorization = (
        service_module.check_ingestion_authorization
    )

    def authorize_then_modify_caller(*args, **kwargs):

        result = original_authorization(
            *args,
            **kwargs,
        )

        assert result.is_valid

        # Exercise shallow mutable content in the
        # caller's mapping after trusted verification.
        mapping.transformations.lifecycle_mapping[
            "complete"
        ] = Lifecycle.START

        return result

    monkeypatch.setattr(
        service_module,
        "check_ingestion_authorization",
        authorize_then_modify_caller,
    )

    result = execute(
        helpers,
        service,
        source,
        mapping,
    )

    assert result.is_successful

    assert result.mapping_context is not None

    assert result.mapping_context.revision_fingerprint == (
        expected_fingerprint
    )

    assert result.mapping_context.correlation_rule == (
        "case_activity_instance"
    )

    assert result.mapping_context.resource_role == "machine"

    assert revision_fingerprint(
        snapshot_mapping(mapping)
    ) != expected_fingerprint


# ---------------------------------------------------------
# Failed ingestion
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "expected_stage",
    [
        IngestionStage.INPUT_VALIDATION,
        IngestionStage.CONFIRMATION,
        IngestionStage.AUTHORIZATION,
        IngestionStage.SOURCE_READING,
        IngestionStage.NORMALIZATION,
    ],
)
def test_failed_ingestion_never_builds_context(
    helpers,
    monkeypatch,
    expected_stage,
):

    source = (
        EXAMPLES / "completion_only.csv"
    ).read_bytes()

    if expected_stage == IngestionStage.SOURCE_READING:

        source = (
            b"case_id,activity,timestamp,activity\n"
            b"P001,A,2026-10-01T08:00:00Z,A\n"
        )

    elif expected_stage == IngestionStage.NORMALIZATION:

        source = (
            b"case_id,activity,timestamp\n"
            b"P001,,2026-10-01T08:00:00Z\n"
        )

    mapping = helpers["make_mapping"](source)

    service = helpers["make_service"](mapping)

    request_source = source

    overrides = {}

    if expected_stage == IngestionStage.INPUT_VALIDATION:

        request_source = b""

    elif expected_stage == IngestionStage.CONFIRMATION:

        request_source = source + b"\n"

    elif expected_stage == IngestionStage.AUTHORIZATION:

        overrides["authorization_ref"] = (
            "invalid-authorization-reference"
        )

    def unexpected_context_construction(*args, **kwargs):

        pytest.fail(
            "Failed ingestion attempted to build a context"
        )

    monkeypatch.setattr(
        service_module,
        "build_verified_mapping_context",
        unexpected_context_construction,
    )

    result = execute(
        helpers,
        service,
        request_source,
        mapping,
        **overrides,
    )

    assert result.stage == expected_stage

    assert not result.is_successful

    assert result.mapping_context is None

    assert result.canonical_log is None

    assert result.diagnostics.errors


@pytest.mark.parametrize(
    "exception_type",
    [ValueError, TypeError],
)
def test_context_binding_failure_is_atomic(
    helpers,
    monkeypatch,
    exception_type,
):

    source = (
        EXAMPLES / "completion_only.csv"
    ).read_bytes()

    mapping = helpers["make_mapping"](source)

    service = helpers["make_service"](mapping)

    def fail_binding(*args, **kwargs):

        raise exception_type(
            "Synthetic confidential implementation detail"
        )

    monkeypatch.setattr(
        service_module,
        "build_verified_mapping_context",
        fail_binding,
    )

    result = execute(
        helpers,
        service,
        source,
        mapping,
    )

    assert not result.is_successful

    assert result.stage == IngestionStage.NORMALIZATION

    assert result.source_event_count == 4

    assert result.normalized_event_count == 0

    assert result.mapping_context is None

    assert result.canonical_log is None

    assert result.diagnostics.errors[-1].code == (
        "MAPPING_CONTEXT_BINDING_FAILED"
    )

    assert "confidential" not in (
        result.model_dump_json()
    )


def test_context_memory_error_is_not_swallowed(
    helpers,
    monkeypatch,
):

    source = (
        EXAMPLES / "completion_only.csv"
    ).read_bytes()

    mapping = helpers["make_mapping"](source)

    service = helpers["make_service"](mapping)

    def fail_binding(*args, **kwargs):

        raise MemoryError()

    monkeypatch.setattr(
        service_module,
        "build_verified_mapping_context",
        fail_binding,
    )

    with pytest.raises(MemoryError):

        execute(
            helpers,
            service,
            source,
            mapping,
        )


# ---------------------------------------------------------
# Ingestion result invariants
# ---------------------------------------------------------


def test_context_round_trip(successful_result):

    restored = IngestionResult.model_validate_json(
        successful_result.model_dump_json()
    )

    assert restored == successful_result

    assert restored.mapping_context is not None

    restored.mapping_context.assert_matches_log(
        restored.canonical_log
    )


def test_synthetic_result_without_context_remains_supported(
    successful_result,
):

    payload = successful_result.model_dump(
        mode="json"
    )

    payload.pop("mapping_context")

    restored = IngestionResult.model_validate(
        payload
    )

    assert restored.is_successful

    assert restored.mapping_context is None


def test_context_cannot_be_attached_to_modified_log(
    successful_result,
):

    payload = successful_result.model_dump(
        mode="json"
    )

    payload["canonical_log"]["events"][0]["activity"] = (
        "Modified activity"
    )

    with pytest.raises(
        ValidationError,
        match="fingerprint does not match",
    ):

        IngestionResult.model_validate(payload)


@pytest.mark.parametrize(
    "stage",
    [
        IngestionStage.INPUT_VALIDATION,
        IngestionStage.CONFIRMATION,
        IngestionStage.AUTHORIZATION,
        IngestionStage.SOURCE_READING,
        IngestionStage.NORMALIZATION,
    ],
)
def test_rejected_result_cannot_carry_context(
    successful_result,
    stage,
):

    with pytest.raises(
        ValidationError,
        match="cannot return a verified mapping context",
    ):

        IngestionResult(
            stage=stage,
            source_event_count=(
                4
                if stage == IngestionStage.NORMALIZATION
                else None
            ),
            mapping_context=(
                successful_result.mapping_context
            ),
            diagnostics=ValidationResult(
                issues=(
                    ValidationIssue(
                        code="SYNTHETIC_FAILURE",
                        message="Synthetic failure.",
                    ),
                )
            ),
        )


def test_rejected_result_cannot_carry_log_without_context(
    successful_result,
):

    with pytest.raises(
        ValidationError,
        match="cannot return a canonical log",
    ):

        IngestionResult(
            stage=IngestionStage.NORMALIZATION,
            source_event_count=(
                successful_result.source_event_count
            ),
            canonical_log=(
                successful_result.canonical_log
            ),
            mapping_context=None,
            diagnostics=ValidationResult(
                issues=(
                    ValidationIssue(
                        code="SYNTHETIC_FAILURE",
                        message="Synthetic failure.",
                    ),
                )
            ),
        )
