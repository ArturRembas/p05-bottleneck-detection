"""Deterministic mapping snapshots and revision fingerprints.

A fingerprint establishes content identity, not trusted approval.
"""

import hashlib
import json

from core.models.mapping import EventLogMapping


FINGERPRINT_VERSION = "p05:mapping-revision:v1"


def _canonical_json(payload: dict) -> bytes:
    """Produce deterministic JSON bytes for the supported domain."""

    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def snapshot_mapping(mapping: EventLogMapping) -> bytes:
    """Capture a structurally revalidated mapping snapshot.

    Preserve explicitly declared optional fields and reject
    invalid modifications before producing the snapshot.
    """

    payload = mapping.model_dump(
        mode="python",
        exclude_unset=True,
        warnings="error",
    )

    validated = EventLogMapping.model_validate(payload)

    return _canonical_json(
        validated.to_contract_dict()
    )


def revision_fingerprint(snapshot: bytes) -> str:
    """Calculate the fingerprint of a mapping revision.

    Approval information is deliberately excluded.
    The input snapshot is structurally validated again.
    """

    mapping = EventLogMapping.model_validate_json(snapshot)

    payload = mapping.to_contract_dict()

    payload.pop("approval")

    revision_bytes = _canonical_json(payload)

    version_prefix = (
        FINGERPRINT_VERSION.encode("ascii") + b"\x00"
    )

    return hashlib.sha256(
        version_prefix + revision_bytes
    ).hexdigest()
