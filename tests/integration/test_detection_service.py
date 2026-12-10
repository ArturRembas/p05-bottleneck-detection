"""Integration tests for the trusted mining-to-detector service."""
from pathlib import Path
import runpy

import pytest
from pydantic import ValidationError

from core.models.capabilities import Capability
from core.models.detection import DetectionPolicy
from core.models.detection_result import DetectionResult
from core.models.mining_outcomes import AnalysisOutcome
from core.models.mining_result import MiningResult
from core.services import detection_service as service

PROFILES = (
    "completion_only", "singletons", "inline", "lifecycle",
    "uncorrelated", "missing_completion", "invalid_redundant_queue",
    "missing_resource_role",
)
REF = "trusted-test-mining-artifact"


@pytest.fixture(scope="module")
def mining_profiles():
    from core.services.mining_service import run_mining
    module = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                "integration" / "test_mining_service.py"))
    helpers = module["helpers"].__wrapped__()

    def run(profile):
        return run_mining(
            module["profile_ingestion"](helpers, profile),
            capability_report_ref="detector-service-original",
            execution_capability_report_ref="detector-service-execution",
        ).mining_result
    return run


def replace_outcome(mining, capability, status, failure_code=None):
    original = mining.outcome_for(capability)
    replacement = AnalysisOutcome(
        assessment=original.assessment, status=status, failure_code=failure_code
    )
    # Reconstruct a validated mining result, rather than bypass its validation.
    return MiningResult(
        original_capability_report=mining.original_capability_report,
        execution_capability_report=mining.execution_capability_report,
        canonical_log_sha256=mining.canonical_log_sha256,
        mapping_revision_fingerprint=mining.mapping_revision_fingerprint,
        event_count=mining.event_count, case_count=mining.case_count,
        outcomes=tuple(replacement if o.capability == capability else o
                       for o in mining.outcomes),
    )


def run(mining, policy=None, ref=REF):
    return service.run_detection(
        mining, DetectionPolicy() if policy is None else policy,
        mining_artifact_ref=ref,
    )


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("thresholds", [(1, 1), (3, 3)])
def test_integrated_profiles(mining_profiles, profile, thresholds):
    mining = mining_profiles(profile)
    before = mining.model_dump_json()
    policy = DetectionPolicy(min_observations=thresholds[0],
                             min_distinct_cases=thresholds[1])
    result = run(mining, policy)
    assert result.provenance.mining_artifact_ref == REF
    assert result.provenance.original_capability_report_ref == mining.original_capability_report.capability_report_ref
    assert result.provenance.execution_capability_report_ref == mining.execution_capability_report.capability_report_ref
    assert result.provenance.canonical_log_sha256 == mining.canonical_log_sha256
    assert result.provenance.mapping_revision_fingerprint == mining.mapping_revision_fingerprint
    assert (result.provenance.event_count, result.provenance.case_count) == (mining.event_count, mining.case_count)
    assert result.policy == policy
    for level, capability in (
        (result.l1, Capability.INTER_EVENT_GAPS),
        (result.l2, Capability.QUEUE_WAITING_TIME),
        (result.l3, Capability.CAPACITY_BOTTLENECK_ASSESSMENT),
    ):
        source = mining.outcome_for(capability)
        assert level.source_assessment == source.assessment
        assert level.execution_status == source.status
        assert level.failure_code == source.failure_code
        if source.result is not None:
            assert level.aggregate_support == source.result.support
    gaps = mining.outcome_for(Capability.INTER_EVENT_GAPS).result
    waits = mining.outcome_for(Capability.QUEUE_WAITING_TIME).result
    assert result.l1.targets == service.detect_l1(gaps, policy)
    assert result.l2.targets == service.detect_l2(waits, policy)
    assert result.reference_comparator == service.build_reference_comparator(gaps)
    assert result.l3.not_assessed and not result.l3.targets
    assert not result.has_failures
    assert DetectionResult.model_validate_json(result.model_dump_json()) == result
    assert run(mining, policy) == result
    assert mining.model_dump_json() == before


@pytest.mark.parametrize("capability", [Capability.INTER_EVENT_GAPS, Capability.QUEUE_WAITING_TIME])
@pytest.mark.parametrize("code", ["execution_error", "invalid_analytical_result"])
def test_upstream_failure_isolation(mining_profiles, capability, code):
    mining = mining_profiles("inline")
    policy = DetectionPolicy(min_observations=1, min_distinct_cases=1)
    baseline = run(mining, policy)
    failed = replace_outcome(mining, capability, "failed", code)
    result = run(failed, policy)
    level = result.l1 if capability == Capability.INTER_EVENT_GAPS else result.l2
    assert result.has_failures
    assert level.execution_status == "failed"
    assert level.failure_code == code
    assert not level.targets and level.aggregate_support is None
    if capability == Capability.INTER_EVENT_GAPS:
        assert result.l2 == baseline.l2
        assert not result.reference_comparator.entries
    else:
        assert result.l1 == baseline.l1
        assert result.reference_comparator == baseline.reference_comparator


@pytest.mark.parametrize("capability,profile", [
    (Capability.INTER_EVENT_GAPS, "singletons"),
    (Capability.QUEUE_WAITING_TIME, "completion_only"),
])
def test_upstream_unavailable_skip(mining_profiles, capability, profile):
    mining = mining_profiles(profile)
    skipped = replace_outcome(mining, capability, "skipped_unavailable_evidence")
    result = run(skipped)
    level = result.l1 if capability == Capability.INTER_EVENT_GAPS else result.l2
    assert level.execution_status == "skipped_unavailable_evidence"
    assert level.failure_code is None and level.aggregate_support is None
    assert not level.targets and not result.has_failures


@pytest.mark.parametrize("invalid", [None, {}, "mining"])
def test_invalid_mining(invalid):
    with pytest.raises(TypeError, match="MiningResult"):
        run(invalid)


def test_invalid_policy(mining_profiles):
    with pytest.raises(TypeError, match="DetectionPolicy"):
        run(mining_profiles("inline"), policy={})


def test_invalid_policy_copy(mining_profiles):
    policy = DetectionPolicy().model_copy(update={"min_observations": 0})
    with pytest.raises(ValidationError):
        run(mining_profiles("inline"), policy)


@pytest.mark.parametrize("ref", ["", " ", None])
def test_invalid_artifact_reference(mining_profiles, ref):
    with pytest.raises(ValidationError):
        run(mining_profiles("inline"), ref=ref)


@pytest.mark.parametrize("algorithm", ["detect_l1", "detect_l2"])
def test_detector_error_propagates(mining_profiles, monkeypatch, algorithm):
    def fail(*args):
        raise RuntimeError("internal detector error")
    monkeypatch.setattr(service, algorithm, fail)
    with pytest.raises(RuntimeError, match="internal detector error"):
        run(mining_profiles("inline"))


@pytest.mark.parametrize("mutation", ["omit", "statistics", "score"])
def test_inconsistent_projection_rejected(mining_profiles, monkeypatch, mutation):
    # The inline profile has no adjacent pairs. Use a lifecycle log with
    # actual transition evidence and check the fixture before injecting faults.
    mining = mining_profiles("lifecycle")
    gaps = mining.outcome_for(Capability.INTER_EVENT_GAPS).result
    assert gaps is not None and gaps.transitions, "Mutation fixture requires transitions"
    original = service.detect_l1
    baseline = original(gaps, DetectionPolicy())
    assert baseline, "Mutation fixture requires L1 assessments"
    assert baseline[0].statistics is not None and baseline[0].score is not None

    def corrupt(source, policy):
        entries = original(source, policy)
        assert entries, "Mutation hook requires L1 assessments"
        first = entries[0]
        if mutation == "omit":
            return entries[1:]
        if mutation == "statistics":
            first = first.model_copy(update={"statistics": None})
        else:
            first = first.model_copy(update={"score": None})
        return (first, *entries[1:])

    expected_message = {
        "omit": "Detector target inventory differs from mining",
        "statistics": "Detector support or statistics differ from mining",
        "score": "Detector exact score differs from mining",
    }[mutation]
    monkeypatch.setattr(service, "detect_l1", corrupt)
    with pytest.raises(service.DetectionSourceMismatchError, match=expected_message):
        run(mining)


def test_unrelated_mining_failure_not_relabelled(mining_profiles):
    mining = mining_profiles("inline")
    baseline = run(mining)
    failed = replace_outcome(mining, Capability.RESOURCE_GROUPING,
                             "failed", "execution_error")
    assert failed.has_failures
    assert run(failed) == baseline
