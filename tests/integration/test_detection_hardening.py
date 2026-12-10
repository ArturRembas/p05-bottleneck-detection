"""Detector hardening: defensive guards and internal fault injection.

These tests do not establish artifact authenticity or external access control.
They deliberately bypass Pydantic construction using model_copy and inject
malformed internal objects. A failure is an actionable hardening finding.
"""
from pathlib import Path
import runpy

import pytest

from core.models.capabilities import Capability
from core.models.detection import DetectionPolicy, RankingStatus
from core.models.mining_outcomes import AnalysisExecutionStatus
from core.models.mining_result import MiningResult
from core.services import detection_service as service

GAP = Capability.INTER_EVENT_GAPS
WAIT = Capability.QUEUE_WAITING_TIME
CAPACITY = Capability.CAPACITY_BOTTLENECK_ASSESSMENT
POLICY = DetectionPolicy(min_observations=1, min_distinct_cases=1)
REF = "hardening-test-mining-artifact"


@pytest.fixture(scope="module")
def helpers():
    module = runpy.run_path(str(Path(__file__).with_name(
        "test_detection_independent_validation.py")))
    minings, _ = module["fixtures"].__wrapped__()
    return module, minings


def run(mining, ref=REF):
    return service.run_detection(mining, POLICY, mining_artifact_ref=ref)


@pytest.mark.parametrize("capability,wrong_source,message", [
    (GAP, None, "Completed L1 requires gap result"),
    (GAP, WAIT, "Completed L1 requires gap result"),
    (WAIT, None, "Completed L2 requires waiting result"),
    (WAIT, GAP, "Completed L2 requires waiting result"),
    (CAPACITY, None, "L3 is reserved and cannot be completed"),
])
def test_defensive_completed_outcome_rejected(helpers, monkeypatch, capability,
                                               wrong_source, message):
    _, minings = helpers
    mining = minings["lifecycle"]
    before = mining.model_dump_json()
    original = MiningResult.outcome_for
    outcome = original(mining, capability)
    source = None if wrong_source is None else original(mining, wrong_source).result
    if wrong_source is not None:
        assert source is not None
    invalid = outcome.model_copy(update={
        "status": AnalysisExecutionStatus.COMPLETED,
        "result": source,
    })

    def inject(self, requested):
        if self is mining and requested == capability:
            return invalid
        return original(self, requested)

    monkeypatch.setattr(MiningResult, "outcome_for", inject)
    with pytest.raises(service.DetectionSourceMismatchError, match=message):
        run(mining)
    assert mining.model_dump_json() == before


def test_wrong_occurrence_metric_rejected(helpers, monkeypatch):
    _, minings = helpers
    mining = minings["lifecycle"]
    original = MiningResult.outcome_for
    processing = original(mining, Capability.PROCESSING_DURATION).result
    assert processing is not None
    invalid = original(mining, WAIT).model_copy(update={"result": processing})

    def inject(self, requested):
        if self is mining and requested == WAIT:
            return invalid
        return original(self, requested)

    monkeypatch.setattr(MiningResult, "outcome_for", inject)
    with pytest.raises(ValueError, match="L2 requires queue waiting"):
        run(mining)


def positive_fixture(helpers, capability):
    module, minings = helpers
    for mining in minings.values():
        rows = module["source_rows"](mining, capability)
        if any(sum(samples) > 0 for _, samples, _ in rows.values()):
            return mining
    pytest.fail("No fixture with positive source evidence")


@pytest.mark.parametrize("capability", [GAP, WAIT])
@pytest.mark.parametrize("mutation", ["suppress", "wrong_rank"])
def test_corrupt_target_state_rejected(helpers, monkeypatch, capability, mutation):
    mining = positive_fixture(helpers, capability)
    baseline = run(mining)
    assert any(a.metric == capability for a in baseline.findings)
    before = mining.model_dump_json()
    algorithm = "detect_l1" if capability == GAP else "detect_l2"
    original = getattr(service, algorithm)

    def corrupt(source, config):
        entries = original(source, config)
        index = next(i for i, a in enumerate(entries)
                     if a.ranking_status == RankingStatus.RANKED)
        target = entries[index]
        updates = ({"ranking_status": RankingStatus.INSUFFICIENT_SUPPORT, "rank": None}
                   if mutation == "suppress" else {"rank": target.rank + 100})
        replacement = target.model_copy(update=updates)
        return entries[:index] + (replacement,) + entries[index+1:]

    monkeypatch.setattr(service, algorithm, corrupt)
    with pytest.raises(ValueError):
        run(mining)
    assert mining.model_dump_json() == before


@pytest.mark.parametrize("mutation", ["omit", "wrong_rank"])
def test_corrupt_reference_rejected(helpers, monkeypatch, mutation):
    mining = positive_fixture(helpers, GAP)
    baseline = run(mining)
    assert baseline.reference_comparator.entries
    original = service.build_reference_comparator

    def corrupt(source):
        comparator = original(source)
        entries = comparator.entries
        if mutation == "omit":
            entries = entries[1:]
        else:
            entries = (entries[0].model_copy(update={"rank": 100}),) + entries[1:]
        return comparator.model_copy(update={"entries": entries})

    monkeypatch.setattr(service, "build_reference_comparator", corrupt)
    with pytest.raises(ValueError):
        run(mining)


def test_reference_is_not_artifact_authentication(helpers):
    """Document current trusted-call contract; not a security guarantee."""
    mining = positive_fixture(helpers, GAP)
    a = run(mining, ref="trusted-workflow-ref-A")
    b = run(mining, ref="trusted-workflow-ref-B")
    assert a.provenance.mining_artifact_ref != b.provenance.mining_artifact_ref
    left, right = a.model_dump(mode="json"), b.model_dump(mode="json")
    left["provenance"].pop("mining_artifact_ref")
    right["provenance"].pop("mining_artifact_ref")
    assert left == right
    print("CHARACTERIZATION: nonblank reference is supplied by caller; "
          "resolution/authorization remains WP-M2-07.")
