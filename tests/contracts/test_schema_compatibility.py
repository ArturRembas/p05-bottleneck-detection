"""Compatibility checks against the TASK-03 v0.1.0 schemas.

The original JSON Schemas remain the structural contract baseline.
Runtime restrictions are tested and documented separately.
"""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from core.models.event_log import CanonicalEventLog
from core.models.mapping import EventLogMapping


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "event_logs"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


SCHEMAS = {
    "canonical": Draft202012Validator(
        load_json(
            ROOT / "schemas" / "canonical_event_log.schema.json"
        ),
        format_checker=FormatChecker(),
    ),
    "mapping": Draft202012Validator(
        load_json(
            ROOT / "schemas" / "event_log_mapping.schema.json"
        ),
        format_checker=FormatChecker(),
    ),
}


MODELS = {
    "canonical": CanonicalEventLog,
    "mapping": EventLogMapping,
}


# Reuse the original TASK-03 structural expectations.

CATALOGUE = load_json(
    EXAMPLES / "validation_cases.json"
)


CHECKS = [
    {
        "file": "canonical_log.json",
        "schema": "canonical",
        "valid": True,
    },
    {
        "file": "confirmed_mapping.example.json",
        "schema": "mapping",
        "valid": True,
    },
]


for case in CATALOGUE["cases"]:
    CHECKS.extend(case.get("schema_checks", []))


def test_catalogue_expectations_are_complete():
    assert len(CATALOGUE["cases"]) == 20
    assert len(CHECKS) == 20


# Structural acceptance does not imply semantic acceptance.

SEMANTIC_REJECTIONS = {
    "validation/vc12_cross_record_duplicate_id.json":
        "Duplicate event_id",
}


@pytest.mark.parametrize(
    "check",
    CHECKS,
    ids=[check["file"] for check in CHECKS],
)
def test_original_contract_expectation(check):
    data = load_json(EXAMPLES / check["file"])

    schema = SCHEMAS[check["schema"]]
    model_class = MODELS[check["schema"]]

    assert schema.is_valid(data) == check["valid"]

    raw_json = json.dumps(data)

    if not check["valid"]:
        with pytest.raises(ValidationError):
            model_class.model_validate_json(raw_json)

        return

    if check["file"] in SEMANTIC_REJECTIONS:
        with pytest.raises(
            ValidationError,
            match=SEMANTIC_REJECTIONS[check["file"]],
        ):
            model_class.model_validate_json(raw_json)

        return

    model = model_class.model_validate_json(raw_json)

    serialized = model.model_dump(
        mode="json",
        exclude_unset=True,
    )

    schema.validate(serialized)

    restored = model_class.model_validate_json(
        json.dumps(serialized)
    )

    assert restored == model

    assert restored.model_dump(
        mode="json",
        exclude_unset=True,
    ) == serialized


# ---------------------------------------------------------------------
# Explicit runtime restrictions
# ---------------------------------------------------------------------

def base_payload(schema_name):
    filename = {
        "canonical": "canonical_log.json",
        "mapping": "confirmed_mapping.example.json",
    }[schema_name]

    return load_json(EXAMPLES / filename)


def replace_value(payload, path, value):
    current = payload

    for key in path[:-1]:
        current = current[key]

    current[path[-1]] = value


@pytest.mark.parametrize(
    ("schema_name", "path", "replacement"),
    [
        (
            "canonical",
            ("events", 0, "source_event_index"),
            0.0,
        ),
        (
            "canonical",
            ("metadata", "mapping_version"),
            1.0,
        ),
        (
            "canonical",
            ("events", 0, "timestamp"),
            "2026-10-01T08:00:00.123456789Z",
        ),
        (
            "mapping",
            ("mapping_version",),
            1.0,
        ),
        (
            "mapping",
            ("approval", "mapping_version"),
            1.0,
        ),
        (
            "mapping",
            ("approval", "confirmed_at"),
            "2026-11-24T15:00:00.123456789Z",
        ),
    ],
)
def test_documented_runtime_restrictions(
    schema_name,
    path,
    replacement,
):
    payload = base_payload(schema_name)

    replace_value(payload, path, replacement)

    # These inputs are valid under the original structural schema.
    SCHEMAS[schema_name].validate(payload)

    # The candidate runtime deliberately rejects them.
    with pytest.raises(ValidationError):
        MODELS[schema_name].model_validate_json(
            json.dumps(payload)
        )


def test_duplicate_source_index_is_semantically_invalid():
    payload = base_payload("canonical")

    second = deepcopy(payload["events"][0])

    payload["events"][0]["event_id"] = "E001"
    second["event_id"] = "E002"

    payload["events"].append(second)

    SCHEMAS["canonical"].validate(payload)

    with pytest.raises(
        ValidationError,
        match="Duplicate source_event_index",
    ):
        CanonicalEventLog.model_validate_json(
            json.dumps(payload)
        )


def test_lossless_extended_fraction_is_supported():
    payload = base_payload("canonical")

    payload["events"][0]["timestamp"] = (
        "2026-10-01T08:00:00.123456000Z"
    )

    SCHEMAS["canonical"].validate(payload)

    model = CanonicalEventLog.model_validate_json(
        json.dumps(payload)
    )

    assert model.events[0].timestamp.microsecond == 123456

    SCHEMAS["canonical"].validate(
        model.model_dump(
            mode="json",
            exclude_unset=True,
        )
    )
