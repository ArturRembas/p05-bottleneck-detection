"""Initial tests of the mapping confirmation boundary."""

import json
from pathlib import Path

import pytest

from core.ingestion.mapping_validator import (
    MappingValidator,
    TrustedApprovalRecord,
)
from core.models.mapping import EventLogMapping
from core.models.mapping_revision import (
    FINGERPRINT_VERSION,
    revision_fingerprint,
    snapshot_mapping,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples" / "event_logs"


class StaticApprovalReader:
    """Test double, not a production approval provider."""

    def __init__(self, record):
        self.record = record

    def get_approval(self, approval_ref):
        return self.record


class UnavailableApprovalReader:
    def get_approval(self, approval_ref):
        raise RuntimeError("Approval store unavailable")


@pytest.fixture
def payload():
    return json.loads(
        (
            EXAMPLES / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )


@pytest.fixture
def source_bytes():
    return (
        EXAMPLES / "mapping_source.csv"
    ).read_bytes()


@pytest.fixture
def trusted_record(payload):
    mapping = EventLogMapping.model_validate(payload)

    approval = mapping.approval

    return TrustedApprovalRecord(
        approval_ref=approval.approval_ref,
        mapping_id=mapping.mapping_id,
        mapping_version=mapping.mapping_version,
        input_sha256=mapping.input_sha256,
        fingerprint_version=FINGERPRINT_VERSION,
        revision_fingerprint=revision_fingerprint(
            snapshot_mapping(mapping)
        ),
        actor_ref=approval.actor_ref,
        confirmed_at=approval.confirmed_at,
        status="active",
    )


def assert_rejected(result, code):
    assert not result.is_valid

    assert result.verified_snapshot is None

    assert result.diagnostics.errors

    assert result.diagnostics.errors[0].code == code


def test_valid_confirmation(
    payload,
    source_bytes,
    trusted_record,
):
    mapping = EventLogMapping.model_validate(payload)

    validator = MappingValidator(
        StaticApprovalReader(trusted_record)
    )

    result = validator.validate(mapping, source_bytes)

    assert result.is_valid

    assert result.diagnostics.errors == ()

    assert result.verified_snapshot == snapshot_mapping(
        mapping
    )


@pytest.mark.parametrize(
    "status",
    ["proposed", "rejected"],
)
def test_non_confirmed_mapping_is_rejected(
    payload,
    source_bytes,
    trusted_record,
    status,
):
    payload["approval"] = {"status": status}

    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        StaticApprovalReader(trusted_record)
    ).validate(mapping, source_bytes)

    assert_rejected(
        result,
        "MAPPING_NOT_CONFIRMED",
    )


def test_changed_source_is_rejected(
    payload,
    source_bytes,
    trusted_record,
):
    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        StaticApprovalReader(trusted_record)
    ).validate(
        mapping,
        source_bytes + b"\n",
    )

    assert_rejected(
        result,
        "SOURCE_HASH_MISMATCH",
    )


def test_declared_confirmation_is_not_sufficient(
    payload,
    source_bytes,
):
    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        StaticApprovalReader(None)
    ).validate(mapping, source_bytes)

    assert_rejected(
        result,
        "TRUSTED_APPROVAL_NOT_FOUND",
    )


@pytest.mark.parametrize(
    "status",
    ["revoked", "superseded"],
)
def test_inactive_approval_is_rejected(
    payload,
    source_bytes,
    trusted_record,
    status,
):
    data = trusted_record.model_dump()
    data["status"] = status

    inactive_record = TrustedApprovalRecord.model_validate(
        data
    )

    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        StaticApprovalReader(inactive_record)
    ).validate(mapping, source_bytes)

    assert_rejected(
        result,
        "TRUSTED_APPROVAL_INACTIVE",
    )


def test_unavailable_approval_store_fails_closed(
    payload,
    source_bytes,
):
    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        UnavailableApprovalReader()
    ).validate(mapping, source_bytes)

    assert_rejected(
        result,
        "APPROVAL_LOOKUP_FAILED",
    )


def test_modified_revision_content_is_rejected(
    payload,
    source_bytes,
    trusted_record,
):
    payload["field_mapping"]["activity"]["name"] += (
        "_modified"
    )

    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        StaticApprovalReader(trusted_record)
    ).validate(mapping, source_bytes)

    assert_rejected(
        result,
        "REVISION_FINGERPRINT_MISMATCH",
    )


def test_verified_snapshot_is_independent_of_mutation(
    payload,
    source_bytes,
):
    payload["transformations"]["lifecycle_mapping"] = {
        "BEGIN": "start",
    }

    mapping = EventLogMapping.model_validate(payload)

    approval = mapping.approval

    record = TrustedApprovalRecord(
        approval_ref=approval.approval_ref,
        mapping_id=mapping.mapping_id,
        mapping_version=mapping.mapping_version,
        input_sha256=mapping.input_sha256,
        fingerprint_version=FINGERPRINT_VERSION,
        revision_fingerprint=revision_fingerprint(
            snapshot_mapping(mapping)
        ),
        actor_ref=approval.actor_ref,
        confirmed_at=approval.confirmed_at,
        status="active",
    )

    validator = MappingValidator(
        StaticApprovalReader(record)
    )

    result = validator.validate(mapping, source_bytes)

    assert result.is_valid

    original_snapshot = result.verified_snapshot

    from core.models.common import Lifecycle

    mapping.transformations.lifecycle_mapping["BEGIN"] = (
        Lifecycle.COMPLETE
    )

    assert snapshot_mapping(mapping) != original_snapshot

    assert result.verified_snapshot == original_snapshot

    assert_rejected(
        validator.validate(mapping, source_bytes),
        "REVISION_FINGERPRINT_MISMATCH",
    )


# ---------------------------------------------------------------------
# Complete confirmation-boundary rejection matrix
# ---------------------------------------------------------------------

from pydantic import ValidationError


class NeverCalledApprovalReader:
    """Verify that invalid requests stop before approval lookup."""

    def __init__(self):
        self.calls = 0

    def get_approval(self, approval_ref):
        self.calls += 1
        return None


@pytest.mark.parametrize(
    ("filename", "expected_code"),
    [
        (
            "vc16_proposed.json",
            "MAPPING_NOT_CONFIRMED",
        ),
        (
            "vc16_rejected.json",
            "MAPPING_NOT_CONFIRMED",
        ),
        (
            "vc16_stale_revision.json",
            "APPROVAL_REVISION_MISMATCH",
        ),
        (
            "vc16_wrong_hash.json",
            "APPROVAL_SOURCE_HASH_MISMATCH",
        ),
    ],
)
def test_original_vc16_fixtures(
    filename,
    expected_code,
    source_bytes,
):
    data = json.loads(
        (
            EXAMPLES / "validation" / filename
        ).read_text(encoding="utf-8")
    )

    mapping = EventLogMapping.model_validate(data)

    reader = NeverCalledApprovalReader()

    result = MappingValidator(reader).validate(
        mapping,
        source_bytes,
    )

    assert_rejected(result, expected_code)

    assert reader.calls == 0


def test_vc16_missing_confirmation_is_structurally_invalid():
    data = json.loads(
        (
            EXAMPLES
            / "validation"
            / "vc16_missing_confirmation.json"
        ).read_text(encoding="utf-8")
    )

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate(data)


@pytest.mark.parametrize(
    "invalid_source",
    [None, "source content", bytearray(b"source")],
)
def test_invalid_source_type_is_rejected(
    payload,
    invalid_source,
):
    mapping = EventLogMapping.model_validate(payload)

    reader = NeverCalledApprovalReader()

    result = MappingValidator(reader).validate(
        mapping,
        invalid_source,
    )

    assert_rejected(
        result,
        "INVALID_SOURCE_BYTES",
    )

    assert reader.calls == 0


def test_invalid_mapping_snapshot_is_rejected(
    payload,
    source_bytes,
):
    mapping = EventLogMapping.model_validate(payload)

    invalid = mapping.model_copy(
        update={"mapping_version": 0}
    )

    reader = NeverCalledApprovalReader()

    result = MappingValidator(reader).validate(
        invalid,
        source_bytes,
    )

    assert_rejected(
        result,
        "INVALID_MAPPING_SNAPSHOT",
    )

    assert reader.calls == 0


def test_declared_approval_mapping_id_mismatch(
    payload,
    source_bytes,
):
    payload["approval"]["mapping_id"] = (
        "different-mapping"
    )

    mapping = EventLogMapping.model_validate(payload)

    reader = NeverCalledApprovalReader()

    result = MappingValidator(reader).validate(
        mapping,
        source_bytes,
    )

    assert_rejected(
        result,
        "APPROVAL_MAPPING_ID_MISMATCH",
    )

    assert reader.calls == 0


def test_invalid_trusted_record_type(
    payload,
    source_bytes,
):
    mapping = EventLogMapping.model_validate(payload)

    reader = StaticApprovalReader(
        {"status": "active"}
    )

    result = MappingValidator(reader).validate(
        mapping,
        source_bytes,
    )

    assert_rejected(
        result,
        "INVALID_TRUSTED_APPROVAL_RECORD",
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mapping_version", 0),
        ("input_sha256", None),
        ("status", "unsupported"),
    ],
)
def test_malformed_trusted_record_is_rejected(
    payload,
    source_bytes,
    trusted_record,
    field,
    value,
):
    malformed_record = trusted_record.model_copy(
        update={field: value}
    )

    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        StaticApprovalReader(malformed_record)
    ).validate(
        mapping,
        source_bytes,
    )

    assert_rejected(
        result,
        "INVALID_TRUSTED_APPROVAL_RECORD",
    )


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("approval_ref", "different-approval"),
        ("mapping_id", "different-mapping"),
        ("mapping_version", 999),
        ("input_sha256", "0" * 64),
        ("actor_ref", "different-reviewer"),
        (
            "confirmed_at",
            "2026-11-25T18:00:00Z",
        ),
    ],
)
def test_trusted_reference_mismatch(
    payload,
    source_bytes,
    trusted_record,
    field,
    replacement,
):
    data = trusted_record.model_dump(
        mode="json"
    )

    data[field] = replacement

    mismatched_record = (
        TrustedApprovalRecord.model_validate(data)
    )

    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        StaticApprovalReader(mismatched_record)
    ).validate(
        mapping,
        source_bytes,
    )

    assert_rejected(
        result,
        "TRUSTED_APPROVAL_REFERENCE_MISMATCH",
    )

    assert result.diagnostics.errors[0].location == (
        "approval",
        field,
    )


def test_unsupported_fingerprint_version(
    payload,
    source_bytes,
    trusted_record,
):
    data = trusted_record.model_dump()

    data["fingerprint_version"] = (
        "p05:mapping-revision:unsupported"
    )

    record = TrustedApprovalRecord.model_validate(
        data
    )

    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        StaticApprovalReader(record)
    ).validate(mapping, source_bytes)

    assert_rejected(
        result,
        "FINGERPRINT_VERSION_MISMATCH",
    )


def test_incorrect_trusted_fingerprint(
    payload,
    source_bytes,
    trusted_record,
):
    data = trusted_record.model_dump()

    data["revision_fingerprint"] = "0" * 64

    record = TrustedApprovalRecord.model_validate(
        data
    )

    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        StaticApprovalReader(record)
    ).validate(mapping, source_bytes)

    assert_rejected(
        result,
        "REVISION_FINGERPRINT_MISMATCH",
    )


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("actor_ref", "fabricated-reviewer"),
        (
            "confirmed_at",
            "2026-12-01T10:00:00Z",
        ),
    ],
)
def test_fabricated_confirmation_references(
    payload,
    source_bytes,
    trusted_record,
    field,
    replacement,
):
    payload["approval"][field] = replacement

    mapping = EventLogMapping.model_validate(payload)

    result = MappingValidator(
        StaticApprovalReader(trusted_record)
    ).validate(mapping, source_bytes)

    assert_rejected(
        result,
        "TRUSTED_APPROVAL_REFERENCE_MISMATCH",
    )


def test_revocation_after_previous_success(
    payload,
    source_bytes,
    trusted_record,
):
    mapping = EventLogMapping.model_validate(payload)

    reader = StaticApprovalReader(trusted_record)

    validator = MappingValidator(reader)

    first = validator.validate(mapping, source_bytes)

    assert first.is_valid

    data = trusted_record.model_dump()
    data["status"] = "revoked"

    reader.record = TrustedApprovalRecord.model_validate(
        data
    )

    second = validator.validate(mapping, source_bytes)

    assert_rejected(
        second,
        "TRUSTED_APPROVAL_INACTIVE",
    )
