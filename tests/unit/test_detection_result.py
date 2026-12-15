"""Integrated detector model tests, with synthetic local contract fixtures."""
import pytest
from pydantic import ValidationError

from core.models.capabilities import CapabilityAssessment, EvidenceCoverage
from core.models.detection import DetectionPolicy, RankingStatus
from core.models.detection_result import DetectionProvenance, DetectionLevelAssessment, DetectionResult
from core.models.detection_ranking import ReferenceComparator
from core.models.mining import MetricSupport
from test_detection_ranking import assessment, reference


def provenance(**changes):
    return DetectionProvenance(**{
        "mining_artifact_ref": "mining-revision-1",
        "original_capability_report_ref": "original",
        "execution_capability_report_ref": "execution",
        "canonical_log_sha256": "a"*64,
        "mapping_revision_fingerprint": "b"*64,
        "event_count": 12,
        "case_count": 3,
        **changes,
    })


def level(category, targets=(), *, status="completed", evidence_status=None,
          denominator=None, cases=None, failure_code=None, implemented=True):
    metric, unit = {
        "L1_delay_hotspot": ("inter_event_gaps", "adjacent_pair"),
        "L2_queue_candidate": ("queue_waiting_time", "occurrence"),
        "L3_capacity_hypothesis": ("capacity_bottleneck_assessment", "resource"),
    }[category]
    n = sum(t.support.eligible_count for t in targets)
    if status == "completed" and denominator is None and all(t.support.denominator is not None for t in targets):
        denominator = sum(t.support.denominator for t in targets)
    if evidence_status is None:
        evidence_status = (
            "unavailable" if not n else
            "available" if all(t.support.evidence_status == "available" for t in targets) else
            "partial"
        )
    coverage = EvidenceCoverage(unit=unit, eligible_count=n, denominator=denominator) if status == "completed" else None
    limitations = () if evidence_status == "available" else ("Synthetic restriction",)
    source = CapabilityAssessment(
        capability=metric, evidence_status=evidence_status,
        implementation_status="implemented" if implemented else "not_implemented",
        scope="full observed log", rationale="Synthetic evidence", limitations=limitations,
        coverage=coverage,
    )
    support = MetricSupport(
        coverage=coverage,
        distinct_case_count=cases if cases is not None else max((t.support.distinct_case_count for t in targets), default=0),
        evidence_status=evidence_status, limitations=limitations,
    ) if coverage is not None else None
    return DetectionLevelAssessment(
        evidence_category=category, source_assessment=source, execution_status=status,
        failure_code=failure_code, aggregate_support=support, targets=targets,
    )


def l3():
    return level("L3_capacity_hypothesis", status="skipped_not_implemented", implemented=False)


def report():
    gaps = (
        assessment("B", (9,9,9), 1, transition=True),
        assessment("C", (3,3,3), 2, transition=True),
        assessment("D", (0,0,0), None, transition=True, state="no_positive_signal"),
    )
    waits = (
        assessment("X", (5,5,5), 1),
        assessment("Y", (2,2,2), 1, status="partial", denominator=4),
        assessment("Z", (), None, status="unavailable", denominator=1, state="unavailable"),
    )
    return DetectionResult(
        provenance=provenance(), policy=DetectionPolicy(),
        reference_comparator=ReferenceComparator(entries=(
            reference("B", (9,9,9), 1),
            reference("C", (3,3,3), 2),
            reference("D", (0,0,0), 3),
        )),
        l1=level("L1_delay_hotspot", gaps),
        l2=level("L2_queue_candidate", waits), l3=l3(),
    )


def test_integrated_projection_and_roundtrip():
    result = report()
    assert [g.key.comparability_class.value for g in result.ranking_groups] == ["full","full","restricted"]
    assert [x.target.identity for x in result.findings] == [("A","B"),("A","C"),("X",),("Y",)]
    assert result.l1.target_counts == dict(ranked=2, insufficient_support=0, no_positive_signal=1, unavailable=0)
    assert result.l2.target_counts[RankingStatus.UNAVAILABLE] == 1
    assert result.l3.not_assessed and not result.has_failures
    serialized = result.model_dump_json()
    assert '"findings"' not in serialized and '"ranking_groups"' not in serialized
    assert DetectionResult.model_validate_json(serialized) == result


@pytest.mark.parametrize("changes", [
    {"mining_artifact_ref": " "}, {"canonical_log_sha256": "bad"},
    {"mapping_revision_fingerprint": "bad"}, {"event_count": 2},
    {"case_count": True}, {"rule_version": "0.2.0"}, {"scope": "window"},
    {"execution_capability_report_ref": "original"},
])
def test_invalid_provenance(changes):
    with pytest.raises(ValidationError):
        provenance(**changes)


@pytest.mark.parametrize("which", ["l1","l2"])
def test_failed_level_preserves_other_findings(which):
    payload = report().model_dump()
    category = "L1_delay_hotspot" if which == "l1" else "L2_queue_candidate"
    payload[which] = level(category, status="failed", failure_code="execution_error",
                           evidence_status="available").model_dump()
    if which == "l1":
        payload["reference_comparator"] = {"entries": []}
    result = DetectionResult.model_validate(payload)
    assert result.has_failures
    assert len(result.findings) == 2
    assert not getattr(result, which).targets


def test_singleton_log_and_unavailable_waiting():
    result = DetectionResult(
        provenance=provenance(event_count=3), policy=DetectionPolicy(),
        reference_comparator=ReferenceComparator(entries=()),
        l1=level("L1_delay_hotspot"),
        l2=level("L2_queue_candidate", (
            assessment("Z", (), None, status="unavailable", denominator=3, state="unavailable"),
        )), l3=l3(),
    )
    assert result.l1.aggregate_support.denominator == 0
    assert result.l2.target_counts[RankingStatus.UNAVAILABLE] == 1
    assert not result.findings and not result.has_failures


def test_skipped_levels_do_not_invent_targets():
    payload = report().model_dump()
    payload["l2"] = level("L2_queue_candidate", status="skipped_unavailable_evidence").model_dump()
    assert DetectionResult.model_validate(payload).l2.target_counts == dict.fromkeys(RankingStatus, 0)
    payload["l2"] = level("L2_queue_candidate", status="skipped_not_implemented", implemented=False).model_dump()
    assert DetectionResult.model_validate(payload).l2.not_assessed


def test_unknown_waiting_denominator_preserved():
    payload = report().model_dump()
    target = assessment("X", (5,5,5), 1, status="partial", denominator=None)
    payload["l2"] = level("L2_queue_candidate", (target,)).model_dump()
    assert DetectionResult.model_validate(payload).l2.aggregate_support.denominator is None


@pytest.mark.parametrize("mutation", [
    "wrong_capability", "l3_completed", "missing_failure_code", "extra_failure_code",
    "implemented_skip", "unimplemented_completed", "available_skip",
    "failed_with_targets", "failed_with_support", "missing_support",
    "assessment_mismatch", "missing_limitations", "wrong_unit",
    "empty_wait_inventory", "wrong_category", "duplicate_target",
    "available_restricted", "missing_observations", "wrong_denominator", "wrong_cases",
    "wrong_dense_rank",
])
def test_invalid_level(mutation):
    r = report()
    p = r.l2.model_dump()
    if mutation == "wrong_capability":
        p["source_assessment"]["capability"] = "processing_duration"
    elif mutation == "l3_completed":
        p = l3().model_dump()
        p["execution_status"] = "completed"
    elif mutation == "missing_failure_code":
        p["execution_status"] = "failed"
    elif mutation == "extra_failure_code":
        p["failure_code"] = "execution_error"
    elif mutation == "implemented_skip":
        p["execution_status"] = "skipped_not_implemented"
    elif mutation == "unimplemented_completed":
        p["source_assessment"]["implementation_status"] = "not_implemented"
    elif mutation == "available_skip":
        p = r.l1.model_dump()
        p["execution_status"] = "skipped_unavailable_evidence"
    elif mutation in ("failed_with_targets", "failed_with_support"):
        p["execution_status"] = "failed"
        p["failure_code"] = "execution_error"
        if mutation == "failed_with_support":
            p["targets"] = ()
    elif mutation == "missing_support":
        p["aggregate_support"] = None
    elif mutation == "assessment_mismatch":
        p["source_assessment"]["coverage"]["denominator"] = 20
    elif mutation == "missing_limitations":
        p["source_assessment"]["limitations"] = ("Other restriction",)
    elif mutation == "wrong_unit":
        p["source_assessment"]["coverage"]["unit"] = "adjacent_pair"
        p["aggregate_support"]["coverage"]["unit"] = "adjacent_pair"
    elif mutation == "empty_wait_inventory":
        p["targets"] = ()
    elif mutation == "wrong_category":
        p["targets"] = (r.l1.targets[0].model_dump(),)
    elif mutation == "duplicate_target":
        p["targets"] += (p["targets"][0],)
    elif mutation == "available_restricted":
        p = r.l1.model_dump()
        p["targets"][0]["support"]["evidence_status"] = "partial"
        p["targets"][0]["support"]["limitations"] = ("Restriction",)
    elif mutation == "missing_observations":
        p["targets"] = p["targets"][1:]
    elif mutation == "wrong_denominator":
        p["source_assessment"]["coverage"]["denominator"] = 20
        p["aggregate_support"]["coverage"]["denominator"] = 20
    elif mutation == "wrong_cases":
        p["aggregate_support"]["distinct_case_count"] = 1
    elif mutation == "wrong_dense_rank":
        p["targets"][0]["rank"] = 2
    with pytest.raises(ValidationError):
        DetectionLevelAssessment.model_validate(p)


@pytest.mark.parametrize("mutation", [
    "wrong_level", "different_policy", "too_many_cases", "too_many_events",
    "wrong_pair_count", "missing_reference", "reference_score", "reference_support",
])
def test_invalid_integrated_result(mutation):
    p = report().model_dump()
    if mutation == "wrong_level":
        p["l1"], p["l2"] = p["l2"], p["l1"]
    elif mutation == "different_policy":
        p["policy"]["min_observations"] = 2
    elif mutation == "too_many_cases":
        p["provenance"]["case_count"] = 2
    elif mutation == "too_many_events":
        p["provenance"]["event_count"] = 8
    elif mutation == "wrong_pair_count":
        p["provenance"]["event_count"] = 13
    elif mutation == "missing_reference":
        p["reference_comparator"]["entries"] = p["reference_comparator"]["entries"][:-1]
    elif mutation == "reference_score":
        p["reference_comparator"]["entries"] = (
            reference("B",(10,10,10),1).model_dump(),
            *p["reference_comparator"]["entries"][1:],
        )
    elif mutation == "reference_support":
        p["reference_comparator"]["entries"][0]["support"]["distinct_case_count"] = 2
    with pytest.raises(ValidationError):
        DetectionResult.model_validate(p)


def test_frozen_models():
    result = report()
    for model, field, value in (
        (result, "policy", DetectionPolicy(min_observations=5)),
        (result.provenance, "mining_artifact_ref", "other"),
        (result.l1, "targets", ()),
    ):
        with pytest.raises(ValidationError):
            setattr(model, field, value)
