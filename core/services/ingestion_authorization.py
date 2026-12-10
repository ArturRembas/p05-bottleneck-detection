"""Application boundary for ingestion authorization.

Mapping confirmation and ingestion authorization are separate.

The injected authorizer must evaluate the request against trusted
application context. Neither a reference nor a mapping snapshot
constitutes authorization evidence on its own.
"""

from typing import Protocol

from pydantic import ConfigDict

from core.models.common import (
    ApprovalStatus,
    DomainModel,
    NonBlankString,
    PositiveInteger,
    SHA256Hex,
    SourceFormat,
)
from core.models.mapping import EventLogMapping
from core.models.mapping_revision import (
    FINGERPRINT_VERSION,
    revision_fingerprint,
)
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)


class IngestionAuthorizationRequest(DomainModel):
    """Exact source and mapping revision submitted for authorization."""

    model_config = ConfigDict(frozen=True)

    authorization_ref: NonBlankString

    input_sha256: SHA256Hex

    source_format: SourceFormat

    mapping_id: NonBlankString

    mapping_version: PositiveInteger

    fingerprint_version: NonBlankString

    revision_fingerprint: SHA256Hex

    approval_ref: NonBlankString


class IngestionAuthorizer(Protocol):
    """Trusted application authorization interface."""

    def is_authorized(
        self,
        request: IngestionAuthorizationRequest,
    ) -> bool:
        """Evaluate the exact request in trusted application context."""
        ...


def _failure(
    code: str,
    message: str,
    location: tuple[str | int, ...] = (),
) -> ValidationResult:

    return ValidationResult(
        issues=(
            ValidationIssue(
                code=code,
                message=message,
                location=location,
            ),
        ),
    )


def check_ingestion_authorization(
    authorizer: IngestionAuthorizer,
    verified_snapshot: bytes,
    *,
    authorization_ref: str,
) -> ValidationResult:
    """Evaluate authorization for a previously verified mapping snapshot.

    The caller must obtain the snapshot from a successful trusted
    mapping verification. This function does not implement V3.

    A successful result permits further processing in the current
    application context. It is not a reusable authorization token.
    """

    if (
        not isinstance(authorization_ref, str)
        or not authorization_ref.strip()
    ):

        return _failure(
            "INGESTION_AUTHORIZATION_REFERENCE_REQUIRED",
            "A non-blank ingestion authorization reference is required.",
            ("authorization_ref",),
        )

    if not isinstance(verified_snapshot, bytes):

        return _failure(
            "INVALID_AUTHORIZATION_MAPPING_SNAPSHOT",
            "The authorization mapping snapshot is invalid.",
        )

    try:

        mapping = EventLogMapping.model_validate_json(
            verified_snapshot
        )

        fingerprint = revision_fingerprint(
            verified_snapshot
        )

    except (ValueError, TypeError):

        return _failure(
            "INVALID_AUTHORIZATION_MAPPING_SNAPSHOT",
            "The authorization mapping snapshot is invalid.",
        )

    if mapping.approval.status != ApprovalStatus.CONFIRMED:

        return _failure(
            "INGESTION_MAPPING_NOT_CONFIRMED",
            "Ingestion authorization requires a confirmed mapping.",
            ("approval", "status"),
        )

    request = IngestionAuthorizationRequest(
        authorization_ref=authorization_ref,
        input_sha256=mapping.input_sha256.lower(),
        source_format=mapping.source_format,
        mapping_id=mapping.mapping_id,
        mapping_version=mapping.mapping_version,
        fingerprint_version=FINGERPRINT_VERSION,
        revision_fingerprint=fingerprint,
        approval_ref=mapping.approval.approval_ref,
    )

    try:

        allowed = authorizer.is_authorized(request)

    except Exception:

        # Do not expose implementation details or sensitive
        # information returned by the authorization provider.

        return _failure(
            "INGESTION_AUTHORIZATION_CHECK_FAILED",
            "The ingestion authorization could not be verified.",
            ("authorization_ref",),
        )

    # Reject truthy values that are not an explicit boolean True.

    if allowed is not True:

        return _failure(
            "INGESTION_NOT_AUTHORIZED",
            "The requested ingestion is not authorized.",
            ("authorization_ref",),
        )

    return ValidationResult()
