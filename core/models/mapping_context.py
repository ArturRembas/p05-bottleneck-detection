"""Internal semantic context for successfully ingested event logs.

A mapping context preserves verified revision information.

It is not a signature, an authorization token or an independent
proof of trusted human confirmation.
"""

import hashlib
import json
from typing import Literal

from pydantic import ConfigDict

from core.models.common import (
    ApprovalStatus,
    DomainModel,
    NonBlankString,
    PositiveInteger,
    SHA256Hex,
    SchemaVersion,
    SourceFormat,
    TimestampSemantics,
)

from core.models.event_log import CanonicalEventLog

from core.models.mapping import EventLogMapping

from core.models.mapping_revision import (
    FINGERPRINT_VERSION,
    revision_fingerprint,
)


LOG_FINGERPRINT_VERSION = "p05:canonical-log:v1"


def canonical_log_sha256(
    log: CanonicalEventLog,
) -> str:
    """Fingerprint the canonical model representation.

    This digest is distinct from the original source checksum.

    Optional fields are serialized using their model values,
    including nulls, for stable model round trips.
    """

    payload = json.dumps(
        log.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")

    return hashlib.sha256(
        LOG_FINGERPRINT_VERSION.encode("ascii")
        + b"\x00"
        + payload
    ).hexdigest()


class VerifiedMappingContext(DomainModel):
    """Internal semantic context bound to one canonical log."""

    model_config = ConfigDict(frozen=True)

    canonical_schema_version: SchemaVersion

    input_sha256: SHA256Hex

    source_format: SourceFormat

    case_notion: NonBlankString

    mapping_id: NonBlankString

    mapping_version: PositiveInteger

    fingerprint_version: Literal[
        "p05:mapping-revision:v1"
    ]

    revision_fingerprint: SHA256Hex

    approval_ref: NonBlankString

    timestamp_semantics: TimestampSemantics

    source_timezone: NonBlankString | None = None

    timestamp_semantics_detail: NonBlankString | None = None

    correlation_rule: Literal[
        "case_activity_instance"
    ] | None = None

    resource_role: NonBlankString | None = None

    canonical_log_fingerprint_version: Literal[
        "p05:canonical-log:v1"
    ] = LOG_FINGERPRINT_VERSION

    canonical_log_sha256: SHA256Hex

    def assert_matches_log(
        self,
        log: CanonicalEventLog,
    ) -> None:
        """Reject inconsistent canonical log bindings."""

        metadata = log.metadata

        expected = (
            self.canonical_schema_version,
            self.input_sha256.lower(),
            self.source_format,
            self.case_notion,
            self.mapping_id,
            self.mapping_version,
            self.timestamp_semantics,
            self.source_timezone,
        )

        actual = (
            metadata.schema_version,
            metadata.input_sha256.lower(),
            metadata.source_format,
            metadata.case_notion,
            metadata.mapping_id,
            metadata.mapping_version,
            metadata.timestamp_semantics,
            metadata.source_timezone,
        )

        if actual != expected:

            raise ValueError(
                "Canonical log metadata does not match "
                "the verified mapping context"
            )

        if (
            canonical_log_sha256(log)
            != self.canonical_log_sha256
        ):

            raise ValueError(
                "Canonical log fingerprint does not match "
                "the verified mapping context"
            )


def build_verified_mapping_context(
    verified_snapshot: bytes,
    log: CanonicalEventLog,
) -> VerifiedMappingContext:
    """Preserve semantics from an already verified mapping snapshot.

    Preconditions:
    - Trusted mapping confirmation has succeeded.
    - Ingestion authorization has succeeded.
    - Normalization has completed using this exact snapshot.

    This function does not independently establish those
    preconditions. It belongs to the trusted ingestion path.
    """

    if not isinstance(verified_snapshot, bytes):

        raise TypeError(
            "Verified mapping snapshot must be bytes"
        )

    mapping = EventLogMapping.model_validate_json(
        verified_snapshot
    )

    if mapping.approval.status != ApprovalStatus.CONFIRMED:

        raise ValueError(
            "Mapping context requires a confirmed mapping"
        )

    context = VerifiedMappingContext(
        canonical_schema_version=mapping.schema_version,
        input_sha256=mapping.input_sha256.lower(),
        source_format=mapping.source_format,
        case_notion=mapping.case_notion,
        mapping_id=mapping.mapping_id,
        mapping_version=mapping.mapping_version,
        fingerprint_version=FINGERPRINT_VERSION,
        revision_fingerprint=revision_fingerprint(
            verified_snapshot
        ),
        approval_ref=mapping.approval.approval_ref,
        timestamp_semantics=mapping.timestamp_semantics,
        source_timezone=mapping.source_timezone,
        timestamp_semantics_detail=(
            mapping.transformations.timestamp_semantics_detail
        ),
        correlation_rule=(
            mapping.transformations.correlation_rule
        ),
        resource_role=(
            mapping.transformations.resource_role
        ),
        canonical_log_sha256=canonical_log_sha256(log),
    )

    context.assert_matches_log(log)

    return context
