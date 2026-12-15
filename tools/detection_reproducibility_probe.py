"""Repeat accepted detector profiles under independent Python hash seeds.

Run from repository root as python -m tools.detection_reproducibility_probe OUTPUT.
No application patches; the inherited CSV/XES adapter substitutes test rows only.
Fingerprints characterize reproducibility, not artifact authenticity.
"""
import hashlib
import json
from pathlib import Path
import runpy
import sys

import pytest
from core.models.detection import DetectionPolicy
from core.models.detection_result import DetectionResult
from core.services.detection_service import run_detection

ROOT = Path(__file__).resolve().parents[1]
POLICIES = ((3, 3), (1, 1))


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      allow_nan=False, separators=(",", ":")).encode("utf-8")


def record(entries, key, mining, thresholds):
    assert key not in entries
    policy = DetectionPolicy(min_observations=thresholds[0],
                             min_distinct_cases=thresholds[1])
    before = mining.model_dump_json()
    ref = "reproducibility:" + key
    result = run_detection(mining, policy, mining_artifact_ref=ref)
    assert not result.has_failures
    assert result.l3.not_assessed and not result.l3.targets
    assert DetectionResult.model_validate_json(result.model_dump_json()) == result
    assert mining.model_dump_json() == before
    payload = result.model_dump(mode="json")
    entries[key] = {"sha256": hashlib.sha256(canonical(payload)).hexdigest(),
                    "payload": payload}


def main():
    entries = {}
    fixtures = runpy.run_path(str(ROOT / "tests/integration/test_detection_independent_validation.py"))
    minings, _ = fixtures["fixtures"].__wrapped__()
    assert len(minings) == 8
    for name, mining in sorted(minings.items()):
        for thresholds in POLICIES:
            record(entries, f"profile:{name}:{thresholds[0]}", mining, thresholds)

    gt = runpy.run_path(str(ROOT / "tests/integration/test_detection_synthetic_ground_truth.py"))
    adapter = gt["adapter"].__wrapped__()
    assert len(gt["SCENARIOS"]) == 8
    for name in gt["SCENARIOS"]:
        profile, cases = gt["scenario"](name)
        for fmt in ("csv", "xes"):
            with pytest.MonkeyPatch.context() as patch:
                mining, _ = gt["ingest_and_mine"](adapter, patch, profile, cases, fmt)
            for thresholds in POLICIES:
                record(entries, f"ground-truth:{name}:{fmt}:{thresholds[0]}",
                       mining, thresholds)
    assert len(entries) == 48
    Path(sys.argv[1]).write_bytes(canonical(entries) + b"\n")
    print("PASS: 48 full detector payloads, round-trip and source immutability.")


if __name__ == "__main__":
    main()
