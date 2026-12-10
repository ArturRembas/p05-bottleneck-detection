"""Standalone WP-M2-06.8 diagnostic; not a new detector or pytest suite."""
from fractions import Fraction
from pathlib import Path
import runpy

from pydantic import TypeAdapter, ValidationError
from core.models.capabilities import Capability
from core.models.detection import DetectionPolicy, DetectionTarget, TargetType
from core.models.mining import (
    ActivityPerformance, OccurrenceIntervalEvidence, ResourceGroupingResult,
    ResourceObservation,
)
from core.models.occurrence import OccurrenceEvidence
from core.detection.l2 import detect_l2


def main():
    assert {"case_id", "activity", "source_event_indices", "queue_entry", "start", "completion"} <= set(OccurrenceEvidence.model_fields)
    assert not ({"station_id", "resource_id", "station_assignment", "waiting_station_id"} & set(OccurrenceEvidence.model_fields))
    assert set(OccurrenceIntervalEvidence.model_fields) == {"metric", "occurrence"}
    assert {"candidate_occurrence_count", "support", "evidence"} <= set(ActivityPerformance.model_fields)
    assert set(ResourceObservation.model_fields) == {"case_id", "source_event_index"}
    assert {"resource_role", "resources", "event_count", "identified_event_count", "support"} <= set(ResourceGroupingResult.model_fields)
    assert set(TargetType) == {"activity", "transition"}
    try:
        TypeAdapter(DetectionTarget).validate_python({"target_type": "workstation", "station_id": "S1"})
    except ValidationError:
        pass
    else:
        raise AssertionError("Unexpected supported workstation target")
    print("PASS: Inherited event/occurrence contract and supported target boundary.")

    # Independent hypothetical coverage oracle; no inferred attribution.
    coverage_if_exclusions_at_s1 = Fraction(3, 6)
    coverage_if_exclusions_at_s2 = Fraction(3, 3)
    assert coverage_if_exclusions_at_s1 == Fraction(1, 2)
    assert coverage_if_exclusions_at_s2 == 1
    assert coverage_if_exclusions_at_s1 != coverage_if_exclusions_at_s2
    print("PASS: Hypothetical denominator ambiguity: 3/6 vs 3/3.")

    from core.services.mining_service import run_mining
    module = runpy.run_path(str(Path("tests/integration/test_mining_service.py").resolve()))
    helpers = module["helpers"].__wrapped__()
    profiles = ("completion_only", "singletons", "inline", "lifecycle",
                "uncorrelated", "missing_completion", "invalid_redundant_queue",
                "missing_resource_role")
    for profile in profiles:
        result = run_mining(
            module["profile_ingestion"](helpers, profile),
            capability_report_ref="station-probe-original",
            execution_capability_report_ref="station-probe-execution",
        ).mining_result
        before = result.model_dump_json()
        waiting = result.outcome_for(Capability.QUEUE_WAITING_TIME)
        resources = result.outcome_for(Capability.RESOURCE_GROUPING)
        assert waiting.is_completed
        for policy in (DetectionPolicy(), DetectionPolicy(min_observations=1, min_distinct_cases=1)):
            assessments = detect_l2(waiting.result, policy)
            assert all(a.target.target_type == TargetType.ACTIVITY for a in assessments)
            source = {a.activity: a for a in waiting.result.activities}
            assert len(assessments) == len(source)
            assert {a.target.activity for a in assessments} == set(source)
            for a in assessments:
                assert a.support == source[a.target.activity].support
                assert a.statistics == source[a.target.activity].statistics
        assert before == result.model_dump_json()
        role = resources.result.resource_role if isinstance(resources.result, ResourceGroupingResult) else None
        print(f"PASS: {profile}: activity_targets={len(assessments)}, recorded_resource_role={role!r}")
    print("PASS: 8/8 activity-scope profile diagnostics; no station attribution inferred.")


if __name__ == "__main__":
    main()
