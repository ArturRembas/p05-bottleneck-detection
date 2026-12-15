"""Tests for the ingestion authorization boundary.

Test doubles simulate authorization decisions. They do not
establish production authentication or real human approval.
"""

import json
from pathlib import Path

import pytest

from pydantic import ValidationError

from core.models.mapping import EventLogMapping
from core.models.mapping_revision import (
    FINGERPRINT_VERSION,
    revision_fingerprint,
    snapshot_mapping,
)
from core.services.ingestion_authorization import (
    IngestionAuthorizationRequest,
    check_ingestion_authorization,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples" / "event_logs"

AUTH_REF = "synthetic-ingestion-authorization-001"


class RecordingAuthorizer:
    """Controlled authorization provider."""

    def __init__(self, allowed=True):

        self.allowed = allowed

        self.requests = []

    def is_authorized(self, request):

        self.requests.append(request)

        return self.allowed


class UnavailableAuthorizer:

    def is_authorized(self, request):

        raise RuntimeError(
            "Synthetic internal provider failure"
        )


class ExactRequestAuthorizer:
    """Test double accepting only one exact request."""

    def __init__(self, expected_request):

        self.expected_request = expected_request

    def is_authorized(self, request):

        return request == self.expected_request


@pytest.fixture
def mapping_payload():

    return json.loads(
        (
            EXAMPLES / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )


@pytest.fixture
def mapping(mapping_payload):

    return EventLogMapping.model_validate(
        mapping_payload
    )


@pytest.fixture
def snapshot(mapping):

    return snapshot_mapping(mapping)


def assert_failure(result, expected_code):

    assert not result.is_valid

    assert len(result.errors) == 1

    assert result.errors[0].code == expected_code


def test_explicit_authorization(snapshot):

    authorizer = RecordingAuthorizer(True)

    result = check_ingestion_authorization(
        authorizer,
        snapshot,
        authorization_ref=AUTH_REF,
    )

    assert result.is_valid

    assert result.issues == ()

    assert len(authorizer.requests) == 1


def test_authorization_binds_exact_mapping_identity(
    mapping,
    snapshot,
):

    authorizer = RecordingAuthorizer()

    result = check_ingestion_authorization(
        authorizer,
        snapshot,
        authorization_ref=AUTH_REF,
    )

    assert result.is_valid

    request = authorizer.requests[0]

    assert isinstance(
        request,
        IngestionAuthorizationRequest,
    )

    assert request.authorization_ref == AUTH_REF

    assert request.input_sha256 == (
        mapping.input_sha256.lower()
    )

    assert request.source_format == mapping.source_format

    assert request.mapping_id == mapping.mapping_id

    assert request.mapping_version == mapping.mapping_version

    assert request.approval_ref == (
        mapping.approval.approval_ref
    )

    assert request.fingerprint_version == (
        FINGERPRINT_VERSION
    )

    assert request.revision_fingerprint == (
        revision_fingerprint(snapshot)
    )


@pytest.mark.parametrize(
    "decision",
    [
        False,
        None,
        0,
        1,
        "true",
        "authorized",
        {},
        {"allowed": True},
    ],
)
def test_non_explicit_authorization_is_denied(
    snapshot,
    decision,
):

    authorizer = RecordingAuthorizer(decision)

    result = check_ingestion_authorization(
        authorizer,
        snapshot,
        authorization_ref=AUTH_REF,
    )

    assert_failure(
        result,
        "INGESTION_NOT_AUTHORIZED",
    )

    assert len(authorizer.requests) == 1


def test_authorization_provider_failure(snapshot):

    result = check_ingestion_authorization(
        UnavailableAuthorizer(),
        snapshot,
        authorization_ref=AUTH_REF,
    )

    assert_failure(
        result,
        "INGESTION_AUTHORIZATION_CHECK_FAILED",
    )

    assert "Synthetic internal provider failure" not in (
        result.errors[0].message
    )


@pytest.mark.parametrize(
    "reference",
    [None, "", "   ", 7, True],
)
def test_invalid_authorization_reference(
    snapshot,
    reference,
):

    authorizer = RecordingAuthorizer()

    result = check_ingestion_authorization(
        authorizer,
        snapshot,
        authorization_ref=reference,
    )

    assert_failure(
        result,
        "INGESTION_AUTHORIZATION_REFERENCE_REQUIRED",
    )

    assert authorizer.requests == []


@pytest.mark.parametrize(
    "snapshot",
    [
        None,
        "",
        {},
        b"",
        b"invalid json",
        b"{}",
        b'{"approval":{"status":"confirmed"}}',
        bytearray(b"{}"),
    ],
)
def test_invalid_mapping_snapshot(snapshot):

    authorizer = RecordingAuthorizer()

    result = check_ingestion_authorization(
        authorizer,
        snapshot,
        authorization_ref=AUTH_REF,
    )

    assert_failure(
        result,
        "INVALID_AUTHORIZATION_MAPPING_SNAPSHOT",
    )

    assert authorizer.requests == []


@pytest.mark.parametrize(
    "status",
    ["proposed", "rejected"],
)
def test_unconfirmed_mapping_cannot_request_authorization(
    mapping_payload,
    status,
):

    mapping_payload["approval"] = {
        "status": status
    }

    mapping = EventLogMapping.model_validate(
        mapping_payload
    )

    authorizer = RecordingAuthorizer()

    result = check_ingestion_authorization(
        authorizer,
        snapshot_mapping(mapping),
        authorization_ref=AUTH_REF,
    )

    assert_failure(
        result,
        "INGESTION_MAPPING_NOT_CONFIRMED",
    )

    assert authorizer.requests == []


def test_request_is_immutable(snapshot):

    authorizer = RecordingAuthorizer()

    check_ingestion_authorization(
        authorizer,
        snapshot,
        authorization_ref=AUTH_REF,
    )

    request = authorizer.requests[0]

    with pytest.raises(ValidationError):

        request.mapping_version = 999


def test_authorization_reference_is_not_a_bearer_permission(
    snapshot,
):

    recording = RecordingAuthorizer()

    check_ingestion_authorization(
        recording,
        snapshot,
        authorization_ref=AUTH_REF,
    )

    exact = ExactRequestAuthorizer(
        recording.requests[0]
    )

    allowed = check_ingestion_authorization(
        exact,
        snapshot,
        authorization_ref=AUTH_REF,
    )

    denied = check_ingestion_authorization(
        exact,
        snapshot,
        authorization_ref="different-reference",
    )

    assert allowed.is_valid

    assert_failure(
        denied,
        "INGESTION_NOT_AUTHORIZED",
    )


@pytest.mark.parametrize(
    "change",
    [
        "source_hash",
        "mapping_revision",
        "mapping_content",
        "approval_reference",
    ],
)
def test_authorization_binds_exact_request(
    mapping_payload,
    snapshot,
    change,
):
    """Exercise exact binding using controlled snapshots.

    Modified snapshots are synthetic boundary test inputs.
    A real service must verify V3 before reaching this function.
    """

    recording = RecordingAuthorizer()

    check_ingestion_authorization(
        recording,
        snapshot,
        authorization_ref=AUTH_REF,
    )

    exact = ExactRequestAuthorizer(
        recording.requests[0]
    )

    if change == "source_hash":

        mapping_payload["input_sha256"] = "b" * 64

        mapping_payload["approval"]["input_sha256"] = (
            "b" * 64
        )

    elif change == "mapping_revision":

        mapping_payload["mapping_version"] = 2

        mapping_payload["approval"]["mapping_version"] = 2

    elif change == "mapping_content":

        mapping_payload["field_mapping"]["activity"]["name"] = (
            "DifferentOperation"
        )

    else:

        mapping_payload["approval"]["approval_ref"] = (
            "different-approval-reference"
        )

    modified = EventLogMapping.model_validate(
        mapping_payload
    )

    result = check_ingestion_authorization(
        exact,
        snapshot_mapping(modified),
        authorization_ref=AUTH_REF,
    )

    assert_failure(
        result,
        "INGESTION_NOT_AUTHORIZED",
    )


def test_authorization_is_evaluated_on_each_invocation(snapshot):

    authorizer = RecordingAuthorizer(True)

    first = check_ingestion_authorization(
        authorizer,
        snapshot,
        authorization_ref=AUTH_REF,
    )

    authorizer.allowed = False

    second = check_ingestion_authorization(
        authorizer,
        snapshot,
        authorization_ref=AUTH_REF,
    )

    assert first.is_valid

    assert_failure(
        second,
        "INGESTION_NOT_AUTHORIZED",
    )

    assert len(authorizer.requests) == 2
