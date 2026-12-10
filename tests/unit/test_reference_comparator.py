"""WP-M2-06.4: exact reference comparator using real mining models.

Synthetic distributions use disjoint two-event cases and observed UTC
endpoints. End-to-end tests additionally reuse the real Mining Service.
"""
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
import runpy

import pytest

from core.detection.reference import build_reference_comparator
from core.models.capabilities import Capability, EvidenceCoverage, EvidenceStatus
from core.models.detection_ranking import ReferenceComparator
from core.models.mining import (
    AdjacentGapEvidence,
    InterEventGapsResult,
    MetricSupport,
    TransitionPerformance,
    duration_statistics_from_microseconds,
)


@pytest.fixture(scope="module")
def mining_helpers():
    from core.services.mining_service import run_mining

    module = runpy.run_path(str(
        Path(__file__).resolve().parents[1] / "integration" / "test_mining_service.py"
    ))
    helpers = module["helpers"].__wrapped__()

    def run(profile):
        ingestion = module["profile_ingestion"](helpers, profile)
        result = run_mining(
            ingestion,
            capability_report_ref="reference-test-original",
            execution_capability_report_ref="reference-test-execution",
        ).mining_result
        outcome = result.outcome_for(Capability.INTER_EVENT_GAPS)
        assert outcome.is_completed
        assert isinstance(outcome.result, InterEventGapsResult)
        return outcome.result

    return run


@pytest.fixture(scope="module")
def gap_provenance(mining_helpers):
    # Synthetic contract fixtures reuse a valid provenance shape from the
    # actual service, not its identity as evidence about the synthetic data.
    return mining_helpers("completion_only").provenance


def support(n, *, partial=False):
    return MetricSupport(
        coverage=EvidenceCoverage(unit="adjacent_pair", eligible_count=n, denominator=n),
        distinct_case_count=n,
        evidence_status=("unavailable" if not n else "partial" if partial else "available"),
        limitations=(("No adjacent observations",) if not n else
                     ("Synthetic ordering restriction",) if partial else ()),
    )


def synthetic_gaps(provenance, populations, *, partial=False):
    # Each tuple is (source activity, target activity, durations in microseconds).
    # All pairs are independent two-event cases, so n = distinct cases.
    transitions = []
    offset = 0
    start = datetime(2000, 1, 1, tzinfo=timezone.utc)
    for source, target, samples in populations:
        evidence = tuple(
            AdjacentGapEvidence(
                case_id=f"case-{offset + i}",
                source_activity=source,
                target_activity=target,
                source_event_index=2 * (offset + i),
                target_event_index=2 * (offset + i) + 1,
                source_timestamp=start,
                target_timestamp=start + timedelta(microseconds=value),
            )
            for i, value in enumerate(samples)
        )
        transitions.append(TransitionPerformance(
            source_activity=source,
            target_activity=target,
            support=support(len(samples), partial=partial),
            statistics=duration_statistics_from_microseconds(samples),
            evidence=evidence,
        ))
        offset += len(samples)

    return InterEventGapsResult(
        provenance=provenance,
        support=support(offset, partial=partial),
        event_count=2 * offset if offset else 1,
        case_count=offset if offset else 1,
        transitions=tuple(transitions),
    )


def assert_source_projection(gaps, comparator):
    # Independent reference oracle: determine ranks by counting distinct
    # exact means strictly greater than each mean. Do not reuse the production
    # sort/rank loop or the production duration property.
    expected = {}
    for item in gaps.transitions:
        intervals = [
            gap.target_timestamp - gap.source_timestamp
            for gap in item.evidence
        ]
        total = sum(
            delta.days * 86_400_000_000 + delta.seconds * 1_000_000 + delta.microseconds
            for delta in intervals
        )
        expected[item.transition] = (
            Fraction(total, len(intervals)), total, item,
        )
    means = {entry[0] for entry in expected.values()}
    ranks = {
        identity: 1 + sum(other > mean for other in means)
        for identity, (mean, _, _) in expected.items()
    }
    assert len(comparator.entries) == len(expected)
    assert [entry.target.identity for entry in comparator.entries] == sorted(
        expected, key=lambda identity: (ranks[identity], identity)
    )
    for entry in comparator.entries:
        identity = entry.target.identity
        mean, total, original = expected[identity]
        assert entry.rank == ranks[identity]
        assert entry.score.mean_microseconds == mean
        assert entry.score.total_duration_microseconds == total
        assert entry.score.sample_count == original.support.eligible_count
        assert entry.support == original.support
        assert entry.statistics == original.statistics


def test_dv01_synthetic_reference(gap_provenance):
    gaps = synthetic_gaps(gap_provenance, [
        ("Fresatura", "Saldatura", (2_130_000_000,) * 4),
        ("Fresatura", "Fresatura", (2_520_000_000,)),
    ])
    result = build_reference_comparator(gaps)
    assert [(e.target.identity, e.rank, e.statistics.mean_seconds,
             e.support.eligible_count) for e in result.entries] == [
        (("Fresatura", "Fresatura"), 1, 2520.0, 1),
        (("Fresatura", "Saldatura"), 2, 2130.0, 4),
    ]
    assert_source_projection(gaps, result)


@pytest.mark.parametrize("partial", [False, True])
def test_unfiltered_zero_singleton_and_exact_ties(gap_provenance, partial):
    gaps = synthetic_gaps(gap_provenance, [
        ("Z", "Q", (0, 0, 0)),
        ("C", "D", (9,) * 5),
        ("B", "C", (3, 9, 15)),
        ("A", "B", (20,)),
    ], partial=partial)
    result = build_reference_comparator(gaps)
    assert [e.rank for e in result.entries] == [1, 2, 2, 3]
    assert [e.target.identity for e in result.entries] == [
        ("A", "B"), ("B", "C"), ("C", "D"), ("Z", "Q"),
    ]
    assert result.entries[-1].score.mean_microseconds == 0
    assert_source_projection(gaps, result)
    assert all(
        e.support.evidence_status == (EvidenceStatus.PARTIAL if partial else EvidenceStatus.AVAILABLE)
        for e in result.entries
    )


def test_float_collision_must_not_create_tie(gap_provenance):
    low = 2 ** 55
    gaps = synthetic_gaps(gap_provenance, [
        ("A", "B", (low,) * 3),
        ("Z", "B", (low + 1,) * 3),
    ])
    result = build_reference_comparator(gaps)
    high_entry, low_entry = result.entries
    assert high_entry.statistics.mean_seconds == low_entry.statistics.mean_seconds
    assert high_entry.score.mean_microseconds - low_entry.score.mean_microseconds == 1
    assert high_entry.target.identity == ("Z", "B")
    assert [e.rank for e in result.entries] == [1, 2]
    assert_source_projection(gaps, result)


def test_fractional_means_and_exact_ties(gap_provenance):
    gaps = synthetic_gaps(gap_provenance, [
        ("A", "B", (0, 1, 1)),
        ("B", "C", (0, 0, 1)),
        ("C", "D", (0, 0, 1, 0, 1, 0)),
        ("D", "E", (0, 1, 1, 1)),
    ])
    result = build_reference_comparator(gaps)
    assert [(e.score.mean_microseconds, e.rank) for e in result.entries] == [
        (Fraction(3, 4), 1), (Fraction(2, 3), 2),
        (Fraction(1, 3), 3), (Fraction(1, 3), 3),
    ]
    assert_source_projection(gaps, result)


def test_empty_inventory(gap_provenance):
    gaps = synthetic_gaps(gap_provenance, [])
    assert build_reference_comparator(gaps).entries == ()


def test_all_zero_tied(gap_provenance):
    gaps = synthetic_gaps(gap_provenance, [
        ("B", "A", (0,)), ("A", "B", (0, 0)),
    ])
    result = build_reference_comparator(gaps)
    assert [e.rank for e in result.entries] == [1, 1]
    assert [e.target.identity for e in result.entries] == [("A", "B"), ("B", "A")]


def test_labels_and_direction_preserved(gap_provenance):
    populations = [
        ("A → B", "C", (1,)), ("A", "B → C", (1,)),
        ("B", "A", (1,)), ("A", "B", (1,)),
        (" A ", "A", (1,)), ("A", "A", (1,)),
    ]
    gaps = synthetic_gaps(gap_provenance, populations)
    result = build_reference_comparator(gaps)
    assert [e.target.identity for e in result.entries] == sorted(
        (source, target) for source, target, _ in populations
    )
    assert all(e.rank == 1 for e in result.entries)


def test_input_order_independence_and_no_mutation(gap_provenance):
    gaps = synthetic_gaps(gap_provenance, [
        ("B", "C", (8, 8)), ("A", "B", (8,)), ("C", "D", (1,)),
    ])
    before = gaps.model_dump_json()
    result = build_reference_comparator(gaps)
    reversed_gaps = InterEventGapsResult.model_validate({
        **gaps.model_dump(mode="python"),
        "transitions": tuple(reversed(gaps.transitions)),
    })
    assert build_reference_comparator(reversed_gaps) == result
    assert gaps.model_dump_json() == before
    assert ReferenceComparator.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("invalid", [None, {}, [], "invalid", 1])
def test_invalid_input_rejected(invalid):
    with pytest.raises(TypeError, match="InterEventGapsResult"):
        build_reference_comparator(invalid)


@pytest.mark.parametrize("profile", ["completion_only", "singletons", "lifecycle"])
def test_real_mining_profiles(mining_helpers, profile):
    gaps = mining_helpers(profile)
    result = build_reference_comparator(gaps)
    assert_source_projection(gaps, result)
    if profile == "singletons":
        assert result.entries == ()
    else:
        assert result.entries
