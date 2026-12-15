"""Ranking contract tests with explicitly specified expected orders."""

import pytest
from pydantic import ValidationError

from core.models.capabilities import EvidenceCoverage
from core.models.detection import ActivityTarget, DetectionPolicy, TransitionTarget
from core.models.detection_assessment import ExactRankingScore, TargetAssessment
from core.models.detection_ranking import (
    RankingGroupKey,
    ReferenceComparator,
    ReferenceTransitionRank,
    SupportedRankingGroup,
)
from core.models.mining import MetricSupport, duration_statistics_from_microseconds


def reference(name, samples, rank, *, cases=None, status="available"):
    n = len(samples)
    return ReferenceTransitionRank(
        target=TransitionTarget(source_activity="A", target_activity=name),
        support=MetricSupport(
            coverage=EvidenceCoverage(unit="adjacent_pair", eligible_count=n, denominator=n),
            distinct_case_count=n if cases is None else cases,
            evidence_status=status,
            limitations=() if status == "available" else ("Ordering restriction",),
        ),
        statistics=duration_statistics_from_microseconds(samples),
        score=ExactRankingScore(total_duration_microseconds=sum(samples), sample_count=n),
        rank=rank,
    )


def assessment(name, samples=(3, 3, 3), rank=1, *, transition=False,
               status="available", denominator=None, policy=None, state="ranked"):
    n = len(samples)
    if denominator is None and status == "available":
        denominator = n
    return TargetAssessment(
        evidence_category="L1_delay_hotspot" if transition else "L2_queue_candidate",
        metric="inter_event_gaps" if transition else "queue_waiting_time",
        view="canonical_event" if transition else "resolved_occurrence",
        target=TransitionTarget(source_activity="A", target_activity=name) if transition else ActivityTarget(activity=name),
        policy=policy or DetectionPolicy(),
        support=MetricSupport(
            coverage=EvidenceCoverage(unit="adjacent_pair" if transition else "occurrence", eligible_count=n, denominator=denominator),
            distinct_case_count=n,
            evidence_status=status,
            limitations=() if status == "available" else ("Synthetic restriction",),
        ),
        statistics=duration_statistics_from_microseconds(samples),
        score=ExactRankingScore(total_duration_microseconds=sum(samples), sample_count=n) if n else None,
        ranking_status=state,
        rank=rank,
    )


def group(*entries):
    return SupportedRankingGroup(key=RankingGroupKey.from_assessment(entries[0]), entries=entries)


def test_reference_unfiltered_singleton_zero_and_ties():
    entries = (
        reference("singleton", (20,), 1),
        reference("B", (9, 9, 9), 2),
        reference("C", (9,)*5, 2, cases=1, status="partial"),
        reference("zero", (0, 0, 0), 3),
    )
    result = ReferenceComparator(entries=entries)
    assert [item.rank for item in result.entries] == [1, 2, 2, 3]
    assert result.entries[0].support.eligible_count == 1
    assert result.entries[2].support.limitations == ("Ordering restriction",)
    assert result.entries[-1].score.mean_microseconds == 0
    assert ReferenceComparator.model_validate_json(result.model_dump_json()) == result


def test_empty_reference_inventory():
    assert ReferenceComparator(entries=()).entries == ()


def test_reference_dv01_design_oracle():
    first = ReferenceTransitionRank.model_validate({
        **reference("Fresatura", (2_520_000_000,), 1).model_dump(),
        "target": {"source_activity": "Fresatura", "target_activity": "Fresatura"},
    })
    second = ReferenceTransitionRank.model_validate({
        **reference("Saldatura", (2_130_000_000,)*4, 2).model_dump(),
        "target": {"source_activity": "Fresatura", "target_activity": "Saldatura"},
    })
    assert ReferenceComparator(entries=(first, second)).entries[0].target.identity == ("Fresatura", "Fresatura")


@pytest.mark.parametrize("changes", [
    {"rank": 0}, {"rank": True}, {"rank": 1.0}, {"rank": "1"},
    {"score": {"total_duration_microseconds": 9, "sample_count": 1}},
    {"score": {"total_duration_microseconds": 10, "sample_count": 3}},
    {"statistics": duration_statistics_from_microseconds((9,))},
    {"statistics": duration_statistics_from_microseconds((4,4,4))},
    {"target": {"target_type": "activity", "activity": "A"}},
])
def test_invalid_reference_entry(changes):
    payload = reference("B", (3,3,3), 1).model_dump()
    with pytest.raises(ValidationError):
        ReferenceTransitionRank.model_validate({**payload, **changes})


@pytest.mark.parametrize("n,denominator,unit,status", [
    (3, 3, "occurrence", "available"),
    (3, 4, "adjacent_pair", "partial"),
    (3, None, "adjacent_pair", "partial"),
    (0, 0, "adjacent_pair", "unavailable"),
])
def test_invalid_reference_support(n, denominator, unit, status):
    payload = reference("B", (3,3,3), 1).model_dump()
    payload["support"] = MetricSupport(
        coverage=EvidenceCoverage(unit=unit, eligible_count=n, denominator=denominator),
        distinct_case_count=n, evidence_status=status,
        limitations=() if status=="available" else ("Restricted",),
    )
    with pytest.raises(ValidationError, match="nonempty observed gap population"):
        ReferenceTransitionRank.model_validate(payload)


def test_reference_total_positive_count_bound():
    # The display float cannot distinguish an impossible exact total.
    from core.models.mining import MAX_ELAPSED_MICROSECONDS
    limit = MAX_ELAPSED_MICROSECONDS
    entry = reference("B", (limit, 0), 1)
    payload = entry.model_dump()
    payload["score"]["total_duration_microseconds"] = limit + 1
    # Depending on float representation, rejection can also occur earlier.
    with pytest.raises(ValidationError):
        ReferenceTransitionRank.model_validate(payload)


@pytest.mark.parametrize("kind", ["reference", "supported"])
@pytest.mark.parametrize("failure", ["duplicate", "ascending", "tie_order", "tie_rank", "rank_gap", "first_rank", "wrong_rank"])
def test_invalid_dense_order(kind, failure):
    def item(name, value, rank):
        if kind == "reference":
            return reference(name, (value,)*3, rank)
        return assessment(name, (value,)*3, rank)
    configurations = {
        "duplicate": [("A", 9, 1), ("A", 3, 2)],
        "ascending": [("A", 3, 1), ("B", 9, 2)],
        "tie_order": [("B", 9, 1), ("A", 9, 1)],
        "tie_rank": [("A", 9, 1), ("B", 9, 2)],
        "rank_gap": [("A", 9, 1), ("B", 9, 1), ("C", 3, 3)],
        "first_rank": [("A", 9, 2)],
        "wrong_rank": [("A", 9, 1), ("B", 3, 1)],
    }
    entries = tuple(item(*args) for args in configurations[failure])
    with pytest.raises(ValidationError):
        if kind == "reference":
            ReferenceComparator(entries=entries)
        else:
            group(*entries)


@pytest.mark.parametrize("kind", ["reference", "supported"])
def test_float_collision_must_not_be_tie(kind):
    lo = 2**55
    def item(name, value, rank):
        return reference(name, (value,)*3, rank) if kind == "reference" else assessment(name, (value,)*3, rank)
    high = item("Z", lo+1, 1)
    low = item("A", lo, 2)
    assert high.statistics.mean_seconds == low.statistics.mean_seconds
    assert high.score.mean_microseconds > low.score.mean_microseconds
    build = (lambda *entries: ReferenceComparator(entries=entries)) if kind == "reference" else group
    assert build(high, low).entries == (high, low)
    with pytest.raises(ValidationError):
        build(high, item("A", lo, 1))


@pytest.mark.parametrize("transition", [False, True])
def test_supported_dense_exact_ties(transition):
    entries = (
        assessment("Z", (12,)*3, 1, transition=transition),
        assessment("B", (9,)*3, 2, transition=transition),
        assessment("C", (9,)*5, 2, transition=transition),
        assessment("A", (1,)*3, 3, transition=transition),
    )
    result = group(*entries)
    assert [x.rank for x in result.entries] == [1, 2, 2, 3]
    assert result.key.target_type == ("transition" if transition else "activity")
    assert SupportedRankingGroup.model_validate_json(result.model_dump_json()) == result


def test_restricted_group_keeps_different_numeric_classes():
    entries = (
        assessment("A", (9,)*3, 1, status="partial", denominator=3),
        assessment("B", (8,)*3, 2, status="partial", denominator=5),
        assessment("C", (7,)*3, 3, status="partial"),
    )
    result = group(*entries)
    assert result.key.comparability_class == "restricted"
    assert [x.coverage_class for x in result.entries] == ["full","partial","unknown"]
    full = group(assessment("D", (1,)*3, 1))
    assert full.entries[0].rank == result.entries[0].rank == 1
    with pytest.raises(ValidationError, match="does not belong"):
        group(entries[0], full.entries[0])


def test_group_rejects_mixed_metrics():
    with pytest.raises(ValidationError, match="does not belong"):
        group(assessment("A"), assessment("B", transition=True))


def test_group_rejects_mixed_policies():
    with pytest.raises(ValidationError, match="mix support policies"):
        group(assessment("A"), assessment("B", policy=DetectionPolicy(min_observations=2)))


def test_empty_supported_group():
    key = RankingGroupKey.from_assessment(assessment("A"))
    with pytest.raises(ValidationError, match="cannot be empty"):
        SupportedRankingGroup(key=key, entries=())


@pytest.mark.parametrize("samples,state,status,denominator", [
    ((0,0,0), "no_positive_signal", "available", 3),
    ((9,), "insufficient_support", "available", 1),
    ((), "unavailable", "unavailable", 3),
])
def test_nonranked_target_excluded_from_group(samples,state,status,denominator):
    item = assessment("B", samples, None, state=state, status=status, denominator=denominator)
    with pytest.raises(ValueError, match="Only ranked"):
        RankingGroupKey.from_assessment(item)
    with pytest.raises(ValidationError, match="Only ranked"):
        group(assessment("A"), item)


@pytest.mark.parametrize("changes", [
    {"metric":"processing_duration"},
    {"target_type":"transition"},
    {"view":"canonical_event"},
    {"scope":"arbitrary_window"},
    {"comparability_class":"unknown"},
])
def test_invalid_group_key(changes):
    key = RankingGroupKey.from_assessment(assessment("A"))
    with pytest.raises(ValidationError):
        RankingGroupKey.model_validate({**key.model_dump(), **changes})


@pytest.mark.parametrize("changes", [
    {"metric":"queue_waiting_time"}, {"view":"resolved_occurrence"},
    {"scope":"arbitrary_window"},
])
def test_reference_scope_and_metric_fixed(changes):
    with pytest.raises(ValidationError):
        ReferenceComparator(entries=(), **changes)


def test_rank_contracts_frozen():
    entry = reference("A", (1,), 1)
    comparator = ReferenceComparator(entries=(entry,))
    supported = group(assessment("A"))
    for model, field, value in [
        (entry, "rank", 2),
        (comparator, "entries", ()),
        (supported, "entries", ()),
        (supported.key, "scope", "other"),
    ]:
        with pytest.raises(ValidationError):
            setattr(model, field, value)
