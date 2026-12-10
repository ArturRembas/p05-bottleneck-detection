"""WP-M2-06.12: end-to-end synthetic signal ground truth.

Expected distributions are derived from a declarative schedule before encoding
or ingestion. The existing CSV/XES acceptance adapter is reused only for
serialization, mapping and authorized ingestion.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
import runpy

import pytest

from core.models.capabilities import Capability
from core.models.detection import DetectionPolicy
from core.services.ingestion_service import IngestionResult
from core.models.mining_result import MiningResult
from core.services.mining_service import run_mining
from core.services.detection_service import run_detection

SCENARIOS = ("sparse_reference", "one_server", "two_servers",
             "long_processing", "isolated_wait", "exact_ties",
             "partial_wait", "repeated_case")
BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
REF = "synthetic-ground-truth-artifact"


def server_schedule(servers):
    """Deterministic FCFS model, known capacity mechanism, no inference."""
    available = [0] * servers
    cases = {}
    for i in range(8):
        arrival = i * 300
        station = min(range(servers), key=lambda k: (available[k], k))
        start = max(arrival, available[station])
        completion = start + 600
        available[station] = completion
        cases[f"C{i:02d}"] = [("CNC", arrival, start, completion)]
    return cases


def sequential_case(case_index, operations):
    """Each operation specifies activity, waiting (None = hidden), service."""
    now = case_index * 10000
    result = []
    for activity, wait, processing in operations:
        start = now + (0 if wait is None else wait)
        completion = start + processing
        result.append((activity, None if wait is None else now, start, completion))
        now = completion
    return result


def scenario(name):
    if name == "one_server":
        return "P2", server_schedule(1)
    if name == "two_servers":
        return "P2", server_schedule(2)
    if name == "sparse_reference":
        # Explicit completion-only observations; no waiting inference.
        cases = {"C00": [("Fresatura", None, None, 0),
                         ("Fresatura", None, None, 2520),
                         ("Saldatura", None, None, 4650)]}
        for i in range(1, 4):
            cases[f"C{i:02d}"] = [
                ("Fresatura", None, None, i * 10000),
                ("Saldatura", None, None, i * 10000 + 2130)]
        return "P1", cases
    if name == "long_processing":
        ops = [[("A", 0, 60), ("CNC", 0, 1200)]] * 3
    elif name == "isolated_wait":
        ops = [[("A", 0, 60), ("CNC", wait, 60)] for wait in (0, 0, 9)]
    elif name == "exact_ties":
        ops = [[("A", 0, 60), ("B", 10, 60), ("C", 10, 60)]] * 3
    elif name == "partial_wait":
        ops = [[("A", 0, 60), ("CNC", wait, 60)]
               for wait in (30, 30, 30, None, None)]
    elif name == "repeated_case":
        ops = [[("CNC", 30, 60)] * 3]
    else:
        raise AssertionError(name)
    return "P2", {f"C{i:02d}": sequential_case(i, case) for i, case in enumerate(ops)}


def truth(cases):
    gaps, waits, processing = defaultdict(list), defaultdict(list), defaultdict(list)
    for case, observations in cases.items():
        for activity, queue, start, completion in observations:
            waits[(activity,)].append((case, None if queue is None else start - queue))
            processing[(activity,)].append((case, None if start is None else completion - start))
        for left, right in zip(observations, observations[1:]):
            gaps[(left[0], right[0])].append((case, right[3] - left[3]))
    return dict(gaps), dict(waits), dict(processing)


def timestamp(seconds):
    return (BASE + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def encode_rows(template, cases, profile):
    """Use inherited source-field vocabulary, never its original values for time."""
    required = {"case_id", "activity", "timestamp"}
    if profile == "P2":
        required |= {"start_timestamp", "queue_entry"}
    assert required <= set(template), (required, tuple(template))
    rows = []
    for case, observations in cases.items():
        for activity, queue, start, completion in observations:
            row = dict(template)
            row.update(case_id=case, activity=activity, timestamp=timestamp(completion))
            if profile == "P2":
                row["start_timestamp"] = timestamp(start)
                row["queue_entry"] = "" if queue is None else timestamp(queue)
            if "activity_instance_id" in row:
                row["activity_instance_id"] = f"I{len(rows):05d}"
            rows.append(row)
    return rows


@pytest.fixture(scope="module")
def adapter():
    module = runpy.run_path(str(Path(__file__).with_name("test_mining_csv_xes_equivalence.py")))
    return module, module["helpers"].__wrapped__()


def ingest_and_mine(adapter, monkeypatch, profile, cases, source_format):
    module, helpers = adapter
    ingest = module["ingest"]
    # Reuse the source adapter, replacing only its synthetic row generator.
    # This is not a patch of application code or of a measured algorithm.
    template = module["reference_rows"](profile)[0]
    rows = encode_rows(template, cases, profile)
    with monkeypatch.context() as patch:
        patch.setitem(ingest.__globals__, "reference_rows", lambda _profile: rows)
        output = ingest(helpers, profile, source_format)
    items = output if isinstance(output, (tuple, list)) else (output,)
    ingestions = [x for x in items if isinstance(x, IngestionResult)]
    assert len(ingestions) == 1, ("Unexpected ingestion adapter return", type(output))
    ingestion = ingestions[0]
    assert ingestion.is_successful
    assert ingestion.canonical_log is not None
    # Mining is executed explicitly; do not use a result possibly returned by
    # the fixture adapter or any of its numerical oracles.
    mining = run_mining(
        ingestion,
        capability_report_ref="ground-truth-original",
        execution_capability_report_ref="ground-truth-execution",
    ).mining_result
    assert isinstance(mining, MiningResult)
    assert mining.event_count == len(rows)
    assert mining.case_count == len(cases)
    return mining, ingestion.canonical_log


def expected(population, policy):
    result = {}
    for key, records in population.items():
        samples = [duration for _, duration in records if duration is not None]
        cases = {case for case, duration in records if duration is not None}
        n = len(samples)
        mean = Fraction(sum(samples), n) if n else None
        status = ("unavailable" if not n else
                  "insufficient_support" if n < policy.min_observations
                  or len(cases) < policy.min_distinct_cases else
                  "no_positive_signal" if not sum(samples) else "ranked")
        group = None if not n else "full" if n == len(records) else "restricted"
        result[key] = (samples, cases, len(records), mean, status, group)
    return result


def assert_target_inventory(level, population, policy):
    wanted = expected(population, policy)
    assert level.execution_status == "completed"
    actual = {a.target.identity: a for a in level.targets}
    assert len(actual) == len(level.targets) == len(wanted)
    assert set(actual) == set(wanted)
    for key, a in actual.items():
        samples, cases, denominator, mean, status, group = wanted[key]
        n = len(samples)
        assert a.support.eligible_count == n
        assert a.support.distinct_case_count == len(cases)
        assert a.support.denominator == denominator
        assert a.ranking_status == status
        assert a.comparability_class == group
        assert a.coverage_class == ("full" if n == denominator else "partial")
        if n:
            assert a.score.sample_count == n
            assert a.score.total_duration_microseconds == sum(samples) * 1000000
            assert a.statistics.mean_seconds == pytest.approx(float(mean), rel=1e-12, abs=0)
            assert a.statistics.positive_count == sum(x > 0 for x in samples)
            assert a.statistics.zero_count == sum(x == 0 for x in samples)
            assert a.statistics.max_seconds == max(samples)
        else:
            assert a.score is None and a.statistics is None
        rank = (1 + len({m for _, _, _, m, s, g in wanted.values()
                         if s == "ranked" and g == group and m > mean})
                if status == "ranked" else None)
        assert a.rank == rank
    return actual


def assert_reference(result, gaps):
    means = {k: Fraction(sum(x for _, x in v), len(v)) for k, v in gaps.items()}
    ordered = sorted(means, key=lambda k: (-means[k], k))
    assert [a.target.identity for a in result.reference_comparator.entries] == ordered
    for a in result.reference_comparator.entries:
        key = a.target.identity
        assert a.score.total_duration_microseconds == sum(x for _, x in gaps[key]) * 1000000
        assert a.score.sample_count == len(gaps[key])
        assert a.rank == 1 + len({m for m in means.values() if m > means[key]})


@pytest.mark.parametrize("name", SCENARIOS)
@pytest.mark.parametrize("thresholds", [(3, 3), (1, 1)], ids=["default", "permissive"])
def test_synthetic_ground_truth(adapter, monkeypatch, name, thresholds):
    profile, cases = scenario(name)
    gaps, waits, processing = truth(cases)
    policy = DetectionPolicy(min_observations=thresholds[0], min_distinct_cases=thresholds[1])
    results = []
    minings = []
    canonical_logs = []
    for source_format in ("csv", "xes"):
        mining, canonical_log = ingest_and_mine(adapter, monkeypatch, profile, cases, source_format)
        result = run_detection(mining, policy, mining_artifact_ref=REF)
        assert not result.has_failures
        l1 = assert_target_inventory(result.l1, gaps, policy)
        l2 = assert_target_inventory(result.l2, waits, policy)
        assert_reference(result, gaps)
        expected_findings = {(metric, key)
                             for metric, population in (("inter_event_gaps", gaps),
                                                        ("queue_waiting_time", waits))
                             for key, row in expected(population, policy).items()
                             if row[4] == "ranked"}
        assert {(a.metric.value, a.target.identity) for a in result.findings} == expected_findings
        assert len(result.findings) == len(expected_findings)
        actual_findings = {(a.metric.value, a.target.identity) for a in result.findings}
        states = [row[4] for population in (gaps, waits)
                  for row in expected(population, policy).values()]
        print(f"GT {name} {source_format} policy={thresholds} "
              f"TP={len(actual_findings & expected_findings)} "
              f"FP={len(actual_findings - expected_findings)} "
              f"FN={len(expected_findings - actual_findings)} "
              f"insufficient={states.count('insufficient_support')} "
              f"unavailable={states.count('unavailable')} "
              f"zero_supported={states.count('no_positive_signal')}")
        assert result.l3.not_assessed and not result.l3.targets
        assert all(a.isolated_positive_wait ==
                   (sum(x is not None and x > 0 for _, x in waits[key]) == 1)
                   for key, a in l2.items())
        source_processing = mining.outcome_for(Capability.PROCESSING_DURATION).result
        assert source_processing is not None
        actual_processing = {(a.activity,): a for a in source_processing.activities}
        assert set(actual_processing) == set(processing)
        for key, records in processing.items():
            durations = [x for _, x in records if x is not None]
            a = actual_processing[key]
            assert a.support.eligible_count == len(durations)
            if durations:
                assert a.statistics.mean_seconds == pytest.approx(sum(durations) / len(durations))
            else:
                assert a.statistics is None
        if name == "one_server":
            assert l2[("CNC",)].statistics.mean_seconds == 1050
            assert l2[("CNC",)].statistics.positive_count == 7
        elif name == "two_servers":
            assert l2[("CNC",)].statistics.mean_seconds == 0
            assert not result.findings
        elif name == "long_processing":
            assert l2[("CNC",)].ranking_status == "no_positive_signal"
            assert actual_processing[("CNC",)].statistics.mean_seconds == 1200
        elif name == "sparse_reference":
            assert result.reference_comparator.entries[0].target.identity == ("Fresatura", "Fresatura")
            if thresholds == (3, 3):
                assert l1[("Fresatura", "Fresatura")].ranking_status == "insufficient_support"
                assert l1[("Fresatura", "Saldatura")].rank == 1
        results.append(result)
        minings.append(mining)
        canonical_logs.append(canonical_log)
    # The canonical-log digest covers metadata as well as events; source
    # format and input checksum differ even for identical observations.
    assert canonical_logs[0].events == canonical_logs[1].events
    assert canonical_logs[0].metadata.source_format == "csv"
    assert canonical_logs[1].metadata.source_format == "xes"
    assert minings[0].canonical_log_sha256 != minings[1].canonical_log_sha256
    assert minings[0].mapping_revision_fingerprint != minings[1].mapping_revision_fingerprint
    # Compare analytical projections, not complete provenance-bearing payloads.
    a, b = results
    assert a.l1.targets == b.l1.targets
    assert a.l2.targets == b.l2.targets
    assert a.reference_comparator == b.reference_comparator
    assert a.findings == b.findings
