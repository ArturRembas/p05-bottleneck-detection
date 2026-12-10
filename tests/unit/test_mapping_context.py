"""Tests for internal mapping context and canonical log binding.

Synthetic snapshots exercise context construction only.
They do not establish trusted approval or authorization.
"""

import json
from pathlib import Path

import pytest

from pydantic import ValidationError

from core.models.event_log import CanonicalEventLog
from core.models.mapping import EventLogMapping

from core.models.mapping_revision import (
    FINGERPRINT_VERSION,
    revision_fingerprint,
    snapshot_mapping,
)

from core.models.mapping_context import (
    VerifiedMappingContext,
    build_verified_mapping_context,
    canonical_log_sha256,
)


ROOT = Path(__file__).resolve().parents[2]

EXAMPLES = ROOT / "examples/event_logs"


def mapping_payload():

    return json.loads(
        (
            EXAMPLES
            / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )


def log_payload():

    return json.loads(
        (
            EXAMPLES
            / "canonical_log.json"
        ).read_text(encoding="utf-8")
    )


def make_snapshot(payload=None):

    if payload is None:

        payload = mapping_payload()

    mapping = EventLogMapping.model_validate(payload)

    return snapshot_mapping(mapping)


def make_log(payload=None):

    if payload is None:

        payload = log_payload()

    return CanonicalEventLog.model_validate(payload)


def test_context_from_original_fixtures():

    snapshot = make_snapshot()

    log = make_log()

    context = build_verified_mapping_context(
        snapshot,
        log,
    )

    assert context.mapping_id == log.metadata.mapping_id

    assert context.mapping_version == (
        log.metadata.mapping_version
    )

    assert context.input_sha256 == (
        log.metadata.input_sha256.lower()
    )

    assert context.source_format == log.metadata.source_format

    assert context.case_notion == log.metadata.case_notion

    assert context.fingerprint_version == FINGERPRINT_VERSION

    assert context.revision_fingerprint == (
        revision_fingerprint(snapshot)
    )

    assert context.approval_ref == (
        mapping_payload()["approval"]["approval_ref"]
    )

    assert context.canonical_log_sha256 == (
        canonical_log_sha256(log)
    )

    context.assert_matches_log(log)


def test_declared_semantics_are_preserved():

    payload = mapping_payload()

    payload["timestamp_semantics"] = "other_observed"

    payload["transformations"].update({
        "timestamp_semantics_detail": (
            "Synthetic observation instant."
        ),
        "correlation_rule": "case_activity_instance",
        "resource_role": "machine",
    })

    canonical = log_payload()

    canonical["metadata"]["timestamp_semantics"] = (
        "other_observed"
    )

    context = build_verified_mapping_context(
        make_snapshot(payload),
        make_log(canonical),
    )

    assert context.timestamp_semantics == "other_observed"

    assert context.timestamp_semantics_detail == (
        "Synthetic observation instant."
    )

    assert context.correlation_rule == (
        "case_activity_instance"
    )

    assert context.resource_role == "machine"


@pytest.mark.parametrize(
    "status",
    ["proposed", "rejected"],
)
def test_unconfirmed_mapping_context_is_rejected(status):

    payload = mapping_payload()

    payload["approval"] = {"status": status}

    with pytest.raises(
        ValueError,
        match="confirmed mapping",
    ):

        build_verified_mapping_context(
            make_snapshot(payload),
            make_log(),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("input_sha256", "f" * 64),
        ("source_format", "xes"),
        ("case_notion", "different_case_notion"),
        ("mapping_id", "different_mapping"),
        ("mapping_version", 99),
        ("timestamp_semantics", "unknown"),
        ("source_timezone", "Pacific/Auckland"),
    ],
)
def test_metadata_mismatch_is_rejected(field, value):

    payload = log_payload()

    assert payload["metadata"].get(field) != value

    payload["metadata"][field] = value

    with pytest.raises(
        ValueError,
        match="metadata does not match",
    ):

        build_verified_mapping_context(
            make_snapshot(),
            make_log(payload),
        )


def test_changed_event_invalidates_log_binding():

    log = make_log()

    context = build_verified_mapping_context(
        make_snapshot(),
        log,
    )

    modified = log_payload()

    modified["events"][0]["activity"] = (
        "Different observed activity"
    )

    changed_log = make_log(modified)

    assert changed_log.metadata == log.metadata

    assert canonical_log_sha256(changed_log) != (
        canonical_log_sha256(log)
    )

    with pytest.raises(
        ValueError,
        match="fingerprint does not match",
    ):

        context.assert_matches_log(changed_log)


def test_changed_mapping_semantics_changes_revision_fingerprint():

    original = mapping_payload()

    modified = mapping_payload()

    modified["transformations"]["resource_role"] = (
        "synthetic-alternative-role"
    )

    log = make_log()

    first = build_verified_mapping_context(
        make_snapshot(original),
        log,
    )

    second = build_verified_mapping_context(
        make_snapshot(modified),
        log,
    )

    assert first.mapping_id == second.mapping_id

    assert first.mapping_version == second.mapping_version

    assert first.revision_fingerprint != (
        second.revision_fingerprint
    )

    assert first.canonical_log_sha256 == (
        second.canonical_log_sha256
    )


def test_context_and_log_round_trip():

    snapshot = make_snapshot()

    log = make_log()

    first = build_verified_mapping_context(
        snapshot,
        log,
    )

    restored_log = CanonicalEventLog.model_validate_json(
        log.model_dump_json()
    )

    second = build_verified_mapping_context(
        snapshot,
        restored_log,
    )

    restored_context = (
        VerifiedMappingContext.model_validate_json(
            first.model_dump_json()
        )
    )

    assert first == second == restored_context

    restored_context.assert_matches_log(restored_log)

    assert first.model_dump_json() == (
        second.model_dump_json()
    )


@pytest.mark.parametrize(
    "snapshot",
    [None, "invalid", b"invalid"],
)
def test_invalid_snapshot_is_rejected(snapshot):

    with pytest.raises((TypeError, ValueError)):

        build_verified_mapping_context(
            snapshot,
            make_log(),
        )


def test_context_is_immutable():

    context = build_verified_mapping_context(
        make_snapshot(),
        make_log(),
    )

    with pytest.raises(ValidationError):

        context.mapping_version = 2
