"""Verification of mapping revisions and trusted approvals.

This module verifies mapping confirmation.
It does not authorize or execute ingestion.
"""

from dataclasses import dataclass
import hashlib
from typing import Literal, Protocol

from pydantic import ConfigDict

from core.models.common import (
    ApprovalStatus,
    DomainModel,
    NonBlankString,
    PositiveInteger,
    SHA256Hex,
    UtcTimestamp,
)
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


class TrustedApprovalRecord(DomainModel):
    """Approval evidence obtained from a trusted application context.

    This model must not be populated from an untrusted client
    or directly from an AI-generated mapping.
    """

    model_config = ConfigDict(frozen=True)

    approval_ref: NonBlankString

    mapping_id: NonBlankString
    mapping_version: PositiveInteger
    input_sha256: SHA256Hex

    fingerprint_version: NonBlankString
    revision_fingerprint: SHA256Hex

    actor_ref: NonBlankString
    confirmed_at: UtcTimestamp

    status: Literal[
        "active",
        "revoked",
        "superseded",
    ]


class ApprovalReader(Protocol):
    """Read current approval evidence from a trusted context."""

    def get_approval(
        self,
        approval_ref: str,
    ) -> TrustedApprovalRecord | None:
        """Return the current record, or None if unavailable.

        Implementations must not derive approval evidence
        from the mapping submitted for verification.
        """
        ...


@dataclass(frozen=True, slots=True)
class MappingValidationResult:
    """Result of mapping confirmation verification.

    A verified snapshot is not an ingestion authorization.
    """

    diagnostics: ValidationResult

    verified_snapshot: bytes | None = None

    @property
    def is_valid(self) -> bool:
        return (
            self.diagnostics.is_valid
            and self.verified_snapshot is not None
        )


def _failure(
    code: str,
    message: str,
    location: tuple[str, ...] = (),
) -> MappingValidationResult:
    return MappingValidationResult(
        diagnostics=ValidationResult(
            issues=(
                ValidationIssue(
                    code=code,
                    message=message,
                    location=location,
                ),
            ),
        ),
    )


class MappingValidator:
    """Verify source identity and trusted mapping confirmation."""

    def __init__(
        self,
        approval_reader: ApprovalReader,
    ) -> None:
        self._approval_reader = approval_reader

    def validate(
        self,
        mapping: EventLogMapping,
        source_bytes: bytes,
    ) -> MappingValidationResult:

        # 1. Capture and revalidate the exact mapping snapshot.

        try:
            snapshot = snapshot_mapping(mapping)

            candidate = EventLogMapping.model_validate_json(
                snapshot
            )

            fingerprint = revision_fingerprint(snapshot)

        except (ValueError, TypeError):
            return _failure(
                "INVALID_MAPPING_SNAPSHOT",
                "The mapping snapshot is structurally invalid.",
            )

        # 2. Verify the actual source bytes.

        if not isinstance(source_bytes, bytes):
            return _failure(
                "INVALID_SOURCE_BYTES",
                "An immutable source byte sequence is required.",
            )

        actual_hash = hashlib.sha256(
            source_bytes
        ).hexdigest()

        if candidate.input_sha256.lower() != actual_hash:
            return _failure(
                "SOURCE_HASH_MISMATCH",
                "The source bytes do not match the mapping.",
                ("input_sha256",),
            )

        # 3. Require a declared confirmation.

        approval = candidate.approval

        if approval.status != ApprovalStatus.CONFIRMED:
            return _failure(
                "MAPPING_NOT_CONFIRMED",
                "The mapping has not been declared confirmed.",
                ("approval", "status"),
            )

        # 4. Validate internal reference consistency.

        if approval.mapping_id != candidate.mapping_id:
            return _failure(
                "APPROVAL_MAPPING_ID_MISMATCH",
                "The approval refers to a different mapping.",
                ("approval", "mapping_id"),
            )

        if approval.mapping_version != candidate.mapping_version:
            return _failure(
                "APPROVAL_REVISION_MISMATCH",
                "The approval refers to a different revision.",
                ("approval", "mapping_version"),
            )

        if (
            approval.input_sha256 is None
            or approval.input_sha256.lower() != actual_hash
        ):
            return _failure(
                "APPROVAL_SOURCE_HASH_MISMATCH",
                "The approval refers to a different source.",
                ("approval", "input_sha256"),
            )

        # 5. Retrieve independent approval evidence.

        try:
            trusted = self._approval_reader.get_approval(
                approval.approval_ref
            )

        except Exception:
            return _failure(
                "APPROVAL_LOOKUP_FAILED",
                "Trusted approval evidence could not be retrieved.",
                ("approval", "approval_ref"),
            )

        if trusted is None:
            return _failure(
                "TRUSTED_APPROVAL_NOT_FOUND",
                "No trusted approval record was found.",
                ("approval", "approval_ref"),
            )

        if not isinstance(trusted, TrustedApprovalRecord):
            return _failure(
                "INVALID_TRUSTED_APPROVAL_RECORD",
                "The trusted approval record is invalid.",
            )

        # Revalidate the record returned by the trusted adapter.
        # Its Python type alone does not establish structural validity.
        try:
            trusted = TrustedApprovalRecord.model_validate(
                trusted.model_dump(
                    mode="python",
                    warnings="error",
                )
            )
        except (ValueError, TypeError):
            return _failure(
                "INVALID_TRUSTED_APPROVAL_RECORD",
                "The trusted approval record is structurally invalid.",
            )

        # 6. Check the current approval status.

        if trusted.status != "active":
            return _failure(
                "TRUSTED_APPROVAL_INACTIVE",
                "The trusted approval is no longer active.",
                ("approval", "approval_ref"),
            )

        # 7. Check the exact approved mapping references.

        reference_checks = (
            (
                trusted.approval_ref,
                approval.approval_ref,
                "approval_ref",
            ),
            (
                trusted.mapping_id,
                candidate.mapping_id,
                "mapping_id",
            ),
            (
                trusted.mapping_version,
                candidate.mapping_version,
                "mapping_version",
            ),
            (
                trusted.input_sha256.lower(),
                actual_hash,
                "input_sha256",
            ),
            (
                trusted.actor_ref,
                approval.actor_ref,
                "actor_ref",
            ),
            (
                trusted.confirmed_at,
                approval.confirmed_at,
                "confirmed_at",
            ),
        )

        for trusted_value, submitted_value, field in reference_checks:
            if trusted_value != submitted_value:
                return _failure(
                    "TRUSTED_APPROVAL_REFERENCE_MISMATCH",
                    f"Trusted approval mismatch: {field}.",
                    ("approval", field),
                )

        # 8. Verify the fingerprint convention.

        if trusted.fingerprint_version != FINGERPRINT_VERSION:
            return _failure(
                "FINGERPRINT_VERSION_MISMATCH",
                "Unsupported approval fingerprint version.",
            )

        # 9. Verify the complete approved revision content.

        if trusted.revision_fingerprint.lower() != fingerprint:
            return _failure(
                "REVISION_FINGERPRINT_MISMATCH",
                "The mapping content differs from the approved revision.",
            )

        # 10. Return the exact verified snapshot.

        return MappingValidationResult(
            diagnostics=ValidationResult(),
            verified_snapshot=snapshot,
        )
