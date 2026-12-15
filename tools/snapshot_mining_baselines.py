"""Capture deterministic mining baselines for refactoring verification.

This script captures valid analytical results, not diagnostic
mutations or performance measurements.
"""

import hashlib
import json
import runpy
import sys

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT))

TESTS = ROOT / "tests" / "integration"


MS = runpy.run_path(
    str(TESTS / "test_mining_service.py")
)

PD = runpy.run_path(
    str(TESTS / "test_processing_duration.py")
)

HELPERS = runpy.run_path(
    str(TESTS / "test_ingestion_acceptance.py")
)


from core.models.capabilities import Capability


PROFILES = (
    "completion_only",
    "singletons",
    "inline",
    "lifecycle",
    "uncorrelated",
    "missing_completion",
    "invalid_redundant_queue",
    "missing_resource_role",
    "invalid_redundant_start",
    "mixed_temporal_evidence",
)


def make_ingestion(profile):

    if profile == "invalid_redundant_start":

        return MS["TC"]["lifecycle_ingestion"](
            HELPERS,
            invalid_redundant=True,
        )

    if profile == "mixed_temporal_evidence":

        return PD["lifecycle"](
            HELPERS,
            [
                (
                    "0001", "Welding", PD["QUEUE"],
                    "W01", "queue_entry", "",
                ),
                (
                    "0001", "Welding", PD["START"],
                    "W01", "start", "",
                ),
                (
                    "0001", "Welding", PD["COMPLETE"],
                    "W01", "complete", "invalid-start",
                ),
                (
                    "0002", "Welding", PD["COMPLETE"],
                    "W02", "complete", "",
                ),
            ],
        )

    return MS["profile_ingestion"](
        HELPERS,
        profile,
    )


def digest(payload):

    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )

    return hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()


def capture(profile):

    ingestion = make_ingestion(profile)

    assert ingestion.is_successful

    output = MS["run"](ingestion)

    result = output.mining_result

    assert not result.has_failures

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 8

    assert sum(
        item.status == "skipped_not_implemented"
        for item in result.outcomes
    ) == 4

    payload = {
        "canonical_log": (
            ingestion.canonical_log.model_dump(mode="json")
        ),
        "quality_report": (
            output.quality_assessment.quality_report
            .model_dump(mode="json")
        ),
        "mining_result": (
            result.model_dump(mode="json")
        ),
    }

    outcome_digests = {
        capability.value: digest(
            result.outcome_for(capability).model_dump(
                mode="json"
            )
        )
        for capability in Capability
    }

    temporal_support = {}

    for capability in (
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ):

        analytical = result.outcome_for(
            capability
        ).result

        temporal_support[capability.value] = {
            "global_support": (
                analytical.support.model_dump(mode="json")
            ),
            "activities": [
                {
                    "activity": item.activity,
                    "support": item.support.model_dump(
                        mode="json"
                    ),
                }
                for item in analytical.activities
            ],
        }

    return {
        "profile": profile,
        "event_count": result.event_count,
        "case_count": result.case_count,
        "payload_sha256": digest(payload),
        "outcome_sha256": outcome_digests,
        "temporal_support": temporal_support,
    }


def main():

    for profile in PROFILES:

        first = capture(profile)

        second = capture(profile)

        assert first == second, (
            f"Non-deterministic baseline: {profile}"
        )

        print(
            json.dumps(
                first,
                sort_keys=True,
                ensure_ascii=True,
                allow_nan=False,
            )
        )


if __name__ == "__main__":

    main()
