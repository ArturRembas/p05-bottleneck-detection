"""Regression tests for explicit source and canonical clock ranges."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.ingestion.timestamp_normalizer import (
    TimestampNormalizationError,
    normalize_iso8601,
)
from core.models.event_log import CanonicalEventLog
from core.models.mapping import EventLogMapping


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "event_logs"


@pytest.mark.parametrize(
    "value",
    [
        "2026-10-01T24:00:00",
        "2026-10-01T24:00:00+02:00",
        "2026-10-01T24:00:00.000000Z",
        "2026-10-01T25:00:00Z",
    ],
)
def test_source_clock_range_is_explicit(value):

    with pytest.raises(TimestampNormalizationError) as exc:
        normalize_iso8601(
            value,
            source_timezone="Europe/Rome",
        )

    assert exc.value.code == "TIMESTAMP_INVALID_DATETIME"


@pytest.mark.parametrize(
    "value",
    [
        "2026-10-01T24:00:00Z",
        "2026-10-01T24:00:00+00:00",
        "2026-10-01T24:00:00.000000Z",
    ],
)
def test_canonical_event_rejects_end_of_day_notation(value):

    payload = json.loads(
        (EXAMPLES / "canonical_log.json").read_text(
            encoding="utf-8"
        )
    )

    payload["events"][0]["timestamp"] = value

    with pytest.raises(ValidationError):
        CanonicalEventLog.model_validate_json(
            json.dumps(payload)
        )


def test_approval_rejects_end_of_day_notation():

    payload = json.loads(
        (
            EXAMPLES / "confirmed_mapping.example.json"
        ).read_text(encoding="utf-8")
    )

    payload["approval"]["confirmed_at"] = (
        "2026-11-24T24:00:00Z"
    )

    with pytest.raises(ValidationError):
        EventLogMapping.model_validate_json(
            json.dumps(payload)
        )
