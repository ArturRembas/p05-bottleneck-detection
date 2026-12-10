"""Independent endpoint oracle and adversarial projection tests (WP-M2-06.11).

The oracle consumes verified MiningResult evidence. It does not repeat ingestion,
occurrence association or PM4Py, and does not call detector scoring/ranking helpers.
"""
from fractions import Fraction
from math import sqrt, isclose
from pathlib import Path
import runpy
import statistics

import pytest

from core.models.capabilities import Capability
from core.models.detection import DetectionPolicy
from core.models.detection_result import DetectionResult
from core.services import detection_service as service

GAP = Capability.INTER_EVENT_GAPS
WAIT = Capability.QUEUE_WAITING_TIME
PROFILES = (
    "completion_only", "singletons", "inline", "lifecycle",
    "uncorrelated", "missing_completion", "invalid_redundant_queue",
    "missing_resource_role",
)
REF = "validation-test-mining-artifact"


@pytest.fixture(scope="module")
def fixtures():
    module = runpy.run_path(str(Path(__file__).with_name("test_detection_service.py")))
    build = module["mining_profiles"].__wrapped__()
    return {name: build(name) for name in PROFILES}, module["replace_outcome"]


def run(mining, policy):
    return service.run_detection(mining, policy, mining_artifact_ref=REF)


def elapsed_us(first, last):
    delta = last - first
    return (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds


def source_rows(mining, capability):
    source = mining.outcome_for(capability).result
    rows = {}
    if source is None:
        return rows
    if capability == GAP:
        for t in source.transitions:
            key = (t.source_activity, t.target_activity)
            assert key not in rows
            rows[key] = (
                t,
                tuple(elapsed_us(e.source_timestamp, e.target_timestamp)
                      for e in t.evidence),
                {e.case_id for e in t.evidence},
            )
    else:
        for a in source.activities:
            key = (a.activity,)
            assert key not in rows
            rows[key] = (
                a,
                tuple(elapsed_us(e.occurrence.queue_entry.instant,
                                 e.occurrence.start.instant)
                      for e in a.evidence),
                {e.occurrence.case_id for e in a.evidence},
            )
    return rows


def assert_statistics(actual, samples):
    if not samples:
        assert actual is None
        return
    seconds = [Fraction(x, 1000000) for x in samples]
    assert actual.count == len(seconds)
    assert actual.positive_count == sum(x > 0 for x in seconds)
    assert actual.zero_count == sum(x == 0 for x in seconds)
    assert all(x >= 0 for x in seconds)
    expected = dict(
        sum_seconds=sum(seconds),
        mean_seconds=statistics.mean(seconds),
        median_seconds=statistics.median(seconds),
        min_seconds=min(seconds),
        max_seconds=max(seconds),
    )
    for field, value in expected.items():
        assert isclose(getattr(actual, field), float(value),
                       rel_tol=1e-12, abs_tol=0), field
    if len(seconds) == 1:
        assert actual.sample_std_seconds is None
    else:
        assert isclose(actual.sample_std_seconds,
                       sqrt(statistics.variance(seconds)),
                       rel_tol=1e-12, abs_tol=0)


def expected_rows(rows, policy):
    expected = {}
    for key, (source, samples, cases) in rows.items():
        n = len(samples)
        denominator = source.support.denominator
        mean = Fraction(sum(samples), n) if n else None
        state = ("unavailable" if not n else
                 "insufficient_support" if n < policy.min_observations
                 or len(cases) < policy.min_distinct_cases else
                 "no_positive_signal" if not sum(samples) else "ranked")
        group = (None if not n else "full"
                 if source.support.evidence_status == "available" else "restricted")
        coverage = ("unknown" if denominator in (None, 0) else
                    "full" if n == denominator else "partial")
        expected[key] = (mean, state, group, coverage)
    return expected


def assert_level(mining, capability, level, policy):
    outcome = mining.outcome_for(capability)
    assert level.source_assessment == outcome.assessment
    assert level.execution_status == outcome.status
    assert level.failure_code == outcome.failure_code
    rows = source_rows(mining, capability)
    expected = expected_rows(rows, policy)
    assert len(level.targets) == len(rows)
    assert [a.target.identity for a in level.targets] == sorted(rows)
    if outcome.result is None:
        assert level.aggregate_support is None
    else:
        assert level.aggregate_support == outcome.result.support
        assert level.aggregate_support.eligible_count == sum(len(r[1]) for r in rows.values())
        assert level.aggregate_support.distinct_case_count == len(
            set().union(*(r[2] for r in rows.values())))
    findings = {}
    for a in level.targets:
        key = a.target.identity
        source, samples, cases = rows[key]
        mean, state, group, coverage = expected[key]
        assert a.metric == capability
        assert a.view == ("canonical_event" if capability == GAP else "resolved_occurrence")
        assert a.evidence_category == ("L1_delay_hotspot" if capability == GAP
                                       else "L2_queue_candidate")
        assert a.policy == policy
        assert a.support == source.support
        assert a.support.eligible_count == len(samples)
        assert a.support.distinct_case_count == len(cases)
        assert a.statistics == source.statistics
        assert_statistics(a.statistics, samples)
        assert a.ranking_status == state
        assert a.comparability_class == group
        assert a.coverage_class == coverage
        if samples:
            assert a.score.sample_count == len(samples)
            assert a.score.total_duration_microseconds == sum(samples)
            assert Fraction(a.score.total_duration_microseconds, a.score.sample_count) == mean
        else:
            assert a.score is None
        assert a.isolated_positive_wait == (
            capability == WAIT and sum(x > 0 for x in samples) == 1)
        if state == "ranked":
            rank = 1 + len({m for m,s,g,_ in expected.values()
                            if s == "ranked" and g == group and m > mean})
            assert a.rank == rank
            findings[(capability.value, key)] = a
        else:
            assert a.rank is None
    return findings


def assert_reference(mining, reference):
    rows = source_rows(mining, GAP)
    means = {k: Fraction(sum(v[1]), len(v[1])) for k,v in rows.items()}
    ordered = sorted(means, key=lambda k: (-means[k], k))
    assert [e.target.identity for e in reference.entries] == ordered
    for e in reference.entries:
        key = e.target.identity
        source, samples, cases = rows[key]
        assert e.support == source.support
        assert e.support.distinct_case_count == len(cases)
        assert e.statistics == source.statistics
        assert_statistics(e.statistics, samples)
        assert e.score.sample_count == len(samples)
        assert e.score.total_duration_microseconds == sum(samples)
        assert e.rank == 1 + len({m for m in means.values() if m > means[key]})


def assert_integrated(mining, result, policy):
    expected = assert_level(mining, GAP, result.l1, policy)
    expected.update(assert_level(mining, WAIT, result.l2, policy))
    assert_reference(mining, result.reference_comparator)
    actual = {(a.metric.value, a.target.identity): a for a in result.findings}
    assert len(result.findings) == len(actual)
    assert actual == expected
    seen = set()
    for group in result.ranking_groups:
        assert group.entries
        group_id = (group.key.metric.value, group.key.comparability_class.value)
        assert group_id not in seen
        seen.add(group_id)
        keys = [k for k,a in expected.items()
                if k[0] == group_id[0] and a.comparability_class == group_id[1]]
        # Ordering by exact integer totals and counts, not display floats.
        keys.sort(key=lambda k: (-Fraction(expected[k].score.total_duration_microseconds,
                                          expected[k].score.sample_count), k[1]))
        assert group.entries == tuple(expected[k] for k in keys)
    assert seen == {(a.metric.value, a.comparability_class.value) for a in expected.values()}
    capacity = mining.outcome_for(Capability.CAPACITY_BOTTLENECK_ASSESSMENT)
    assert result.l3.source_assessment == capacity.assessment
    assert result.l3.execution_status == capacity.status == "skipped_not_implemented"
    assert result.l3.not_assessed and not result.l3.targets
    assert result.provenance.mining_artifact_ref == REF
    assert result.provenance.canonical_log_sha256 == mining.canonical_log_sha256
    assert result.provenance.mapping_revision_fingerprint == mining.mapping_revision_fingerprint
    assert result.provenance.original_capability_report_ref == mining.original_capability_report.capability_report_ref
    assert result.provenance.execution_capability_report_ref == mining.execution_capability_report.capability_report_ref
    assert (result.provenance.event_count, result.provenance.case_count) == (
        mining.event_count, mining.case_count)
    assert result.policy == policy
    assert DetectionResult.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("thresholds", [(1,1),(3,3),(100,100)])
def test_independent_integrated_oracle(fixtures, profile, thresholds):
    mining = fixtures[0][profile]
    before = mining.model_dump_json()
    policy = DetectionPolicy(min_observations=thresholds[0], min_distinct_cases=thresholds[1])
    result = run(mining, policy)
    assert_integrated(mining, result, policy)
    assert mining.model_dump_json() == before


def find_fixture(minings, capability, *, other_positive=False):
    """Choose a source fixture by evidence, not by detector output."""
    other = WAIT if capability == GAP else GAP
    for profile in ("lifecycle", "inline", *PROFILES):
        mining = minings[profile]
        rows = source_rows(mining, capability)
        if not any(samples for _,samples,_ in rows.values()):
            continue
        if other_positive and not any(sum(samples) > 0 for _,samples,_ in
                                      source_rows(mining, other).values()):
            continue
        return mining
    pytest.fail("No fixture with the required nonempty evidence")


@pytest.mark.parametrize("capability", [GAP, WAIT])
@pytest.mark.parametrize("failure_code", ["execution_error", "invalid_analytical_result"])
def test_nonvacuous_failure_isolation(fixtures, capability, failure_code):
    minings, replace_outcome = fixtures
    mining = find_fixture(minings, capability, other_positive=True)
    policy = DetectionPolicy(min_observations=1, min_distinct_cases=1)
    baseline = run(mining, policy)
    other = WAIT if capability == GAP else GAP
    survivors = tuple(a for a in baseline.findings if a.metric == other)
    assert survivors, "Fixture must have actual findings in surviving level"
    modified = replace_outcome(mining, capability, "failed", failure_code)
    result = run(modified, policy)
    assert result.has_failures
    assert_integrated(modified, result, policy)
    assert result.findings == survivors
    assert (result.l2 if other == WAIT else result.l1) == (
        baseline.l2 if other == WAIT else baseline.l1)


@pytest.mark.parametrize("capability", [GAP, WAIT])
@pytest.mark.parametrize("mutation", ["omit", "duplicate", "support", "score"])
def test_adversarial_source_projection(fixtures, monkeypatch, capability, mutation):
    mining = find_fixture(fixtures[0], capability)
    policy = DetectionPolicy(min_observations=1, min_distinct_cases=1)
    algorithm = "detect_l1" if capability == GAP else "detect_l2"
    original = getattr(service, algorithm)
    before = mining.model_dump_json()

    def corrupt(source, config):
        entries = original(source, config)
        index = next(i for i, a in enumerate(entries) if a.score is not None)
        target = entries[index]
        if mutation == "omit":
            return entries[:index] + entries[index+1:]
        if mutation == "duplicate":
            return entries + (target,)
        if mutation == "support":
            altered = target.support.model_copy(update={
                "limitations": target.support.limitations + ("Injected test limitation",)
            })
            replacement = target.model_copy(update={"support": altered})
        else:
            altered = target.score.model_copy(update={
                "total_duration_microseconds": target.score.total_duration_microseconds + 1
            })
            replacement = target.model_copy(update={"score": altered})
        return entries[:index] + (replacement,) + entries[index+1:]

    message = {
        "omit": "Detector target inventory differs from mining",
        "duplicate": "Detector target inventory differs from mining",
        "support": "Detector support or statistics differ from mining",
        "score": "Detector exact score differs from mining",
    }[mutation]
    monkeypatch.setattr(service, algorithm, corrupt)
    with pytest.raises(service.DetectionSourceMismatchError, match=message):
        run(mining, policy)
    assert mining.model_dump_json() == before
