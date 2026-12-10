"""Tests for deterministic mapping revision identity."""

from copy import deepcopy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.models.common import Lifecycle
from core.models.mapping import EventLogMapping
from core.models.mapping_revision import (
    revision_fingerprint,
    snapshot_mapping,
)


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def payload():
    path = (
        ROOT
        / "examples"
        / "event_logs"
        / "confirmed_mapping.example.json"
    )

    return json.loads(
        path.read_text(encoding="utf-8")
    )


def fingerprint(payload):
    mapping = EventLogMapping.model_validate(payload)

    return revision_fingerprint(
        snapshot_mapping(mapping)
    )


def test_fingerprint_format(payload):
    digest = fingerprint(payload)

    assert len(digest) == 64
    assert all(c in "0123456789abcdef" for c in digest)


def test_fingerprint_is_deterministic(payload):
    assert fingerprint(payload) == fingerprint(payload)


def test_dictionary_order_does_not_change_fingerprint(payload):
    original = fingerprint(payload)

    reordered = dict(
        reversed(list(payload.items()))
    )

    reordered["field_mapping"] = dict(
        reversed(list(
            payload["field_mapping"].items()
        ))
    )

    assert fingerprint(reordered) == original


def test_approval_does_not_change_revision_identity(payload):
    original = fingerprint(payload)

    payload["approval"] = {"status": "proposed"}

    assert fingerprint(payload) == original


def test_approval_is_preserved_in_snapshot(payload):
    mapping = EventLogMapping.model_validate(payload)

    snapshot = snapshot_mapping(mapping)

    restored = EventLogMapping.model_validate_json(
        snapshot
    )

    assert restored.approval == mapping.approval


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mapping_id", "different-mapping"),
        ("mapping_version", 999),
        ("case_notion", "different-case-notion"),
        ("timestamp_semantics", "unknown"),
    ],
)
def test_metadata_changes_fingerprint(payload, field, value):
    original = fingerprint(payload)

    payload[field] = value

    assert fingerprint(payload) != original


def test_source_hash_changes_fingerprint(payload):
    original = fingerprint(payload)

    current_hash = payload["input_sha256"]

    payload["input_sha256"] = (
        "a" * 64
        if current_hash != "a" * 64
        else "b" * 64
    )

    assert fingerprint(payload) != original


def test_selector_changes_fingerprint(payload):
    original = fingerprint(payload)

    payload["field_mapping"]["activity"]["name"] += "_modified"

    assert fingerprint(payload) != original


def test_parsing_rule_changes_fingerprint(payload):
    original = fingerprint(payload)

    current = payload["transformations"]["timestamp_format"]

    payload["transformations"]["timestamp_format"] = (
        "%Y-%m-%d" if current != "%Y-%m-%d" else "ISO8601"
    )

    assert fingerprint(payload) != original


def test_omission_and_explicit_null_are_distinguished(payload):
    payload.pop("source_timezone", None)

    original = fingerprint(payload)

    payload["source_timezone"] = None

    assert fingerprint(payload) != original


def test_snapshot_is_independent_of_subsequent_mutation(payload):
    payload["transformations"]["lifecycle_mapping"] = {
        "BEGIN": "start",
    }

    mapping = EventLogMapping.model_validate(payload)

    snapshot = snapshot_mapping(mapping)
    original = revision_fingerprint(snapshot)

    mapping.transformations.lifecycle_mapping["BEGIN"] = (
        Lifecycle.COMPLETE
    )

    modified = snapshot_mapping(mapping)

    assert snapshot != modified

    assert revision_fingerprint(snapshot) == original

    assert revision_fingerprint(modified) != original


def test_invalid_model_copy_is_rejected(payload):
    mapping = EventLogMapping.model_validate(payload)

    invalid = mapping.model_copy(
        update={"mapping_version": 0}
    )

    with pytest.raises(ValidationError):
        snapshot_mapping(invalid)


def test_invalid_snapshot_is_rejected():
    with pytest.raises(ValidationError):
        revision_fingerprint(b"{}")


def test_snapshot_round_trip(payload):
    mapping = EventLogMapping.model_validate(payload)

    original = snapshot_mapping(mapping)

    restored = EventLogMapping.model_validate_json(
        original
    )

    assert snapshot_mapping(restored) == original


def test_rule_changes_with_same_revision_are_detected(payload):
    modified = deepcopy(payload)

    modified["transformations"]["additional_null_markers"] = [
        "NA",
        "NULL",
    ]

    assert modified["mapping_id"] == payload["mapping_id"]

    assert modified["mapping_version"] == payload["mapping_version"]

    assert fingerprint(modified) != fingerprint(payload)
