"""Conformance tests for WP-M2-06.2a internal detection contracts."""

import pytest
from pydantic import TypeAdapter, ValidationError

from core.models.detection import (
    ActivityTarget,
    DetectionPolicy,
    DetectionTarget,
    EvidenceCategory,
    RankingStatus,
    TargetType,
    TransitionTarget,
)


TARGET_ADAPTER = TypeAdapter(DetectionTarget)


def test_detector_vocabulary():
    assert {item.value for item in EvidenceCategory} == {
        "L1_delay_hotspot", "L2_queue_candidate", "L3_capacity_hypothesis",
    }
    assert {item.value for item in TargetType} == {"transition", "activity"}
    assert {item.value for item in RankingStatus} == {
        "ranked", "insufficient_support", "no_positive_signal", "unavailable",
    }


def test_default_policy():
    assert DetectionPolicy().model_dump(mode="json") == {
        "policy_version": "0.1.0",
        "min_observations": 3,
        "min_distinct_cases": 3,
    }


@pytest.mark.parametrize("n,c", [(1, 1), (10, 2), (2, 10), (100, 100)])
def test_independent_support_thresholds(n, c):
    policy = DetectionPolicy(min_observations=n, min_distinct_cases=c)
    assert (policy.min_observations, policy.min_distinct_cases) == (n, c)
    assert DetectionPolicy.model_validate_json(policy.model_dump_json()) == policy


@pytest.mark.parametrize("field", ["min_observations", "min_distinct_cases"])
@pytest.mark.parametrize("value", [0, -1, True, False, 3.0, "3", None])
def test_invalid_support_threshold(field, value):
    with pytest.raises(ValidationError):
        DetectionPolicy(**{field: value})


@pytest.mark.parametrize("value", ["0.2.0", "", 1, None])
def test_unsupported_policy_version(value):
    with pytest.raises(ValidationError):
        DetectionPolicy(policy_version=value)


@pytest.mark.parametrize("field,value", [
    ("severity", "HIGH"), ("top_k", 1), ("minimum_duration_seconds", 100),
    ("confidence", 0.9), ("min_observation", 3),
])
def test_policy_rejects_unreviewed_parameters(field, value):
    with pytest.raises(ValidationError):
        DetectionPolicy(**{field: value})


@pytest.mark.parametrize("model,field,value", [
    (DetectionPolicy(), "min_observations", 10),
    (TransitionTarget(source_activity="A", target_activity="B"), "source_activity", "C"),
    (ActivityTarget(activity="A"), "activity", "B"),
])
def test_models_are_frozen(model, field, value):
    with pytest.raises(ValidationError, match="frozen"):
        setattr(model, field, value)


@pytest.mark.parametrize("source,target", [
    ("A", "B"), ("B", "A"), ("A", "A"),
    ("A → B", "C"), ("A", "B → C"), (" Fresatura ", "Saldatura"),
    ("001", "01"), ("a", "A"),
])
def test_transition_identity(source, target):
    item = TransitionTarget(source_activity=source, target_activity=target)
    assert item.identity == (source, target)
    assert item.target_type == TargetType.TRANSITION
    assert item.model_dump(mode="json") == {
        "target_type": "transition", "source_activity": source, "target_activity": target,
    }
    assert TARGET_ADAPTER.validate_json(item.model_dump_json()) == item


def test_transition_direction_and_separator_are_not_collapsed():
    def edge(a, b):
        return TransitionTarget(source_activity=a, target_activity=b)
    assert edge("A", "B") != edge("B", "A")
    assert edge("A → B", "C").identity != edge("A", "B → C").identity


@pytest.mark.parametrize("activity", ["A", " A ", "001", "Fresatura → Saldatura", "saldatùra"])
def test_activity_identity(activity):
    item = ActivityTarget(activity=activity)
    assert item.identity == (activity,)
    assert item.target_type == TargetType.ACTIVITY
    assert item.model_dump(mode="json") == {"target_type": "activity", "activity": activity}
    assert TARGET_ADAPTER.validate_json(item.model_dump_json()) == item


@pytest.mark.parametrize("model,field,base", [
    (TransitionTarget, "source_activity", {"target_activity": "B"}),
    (TransitionTarget, "target_activity", {"source_activity": "A"}),
    (ActivityTarget, "activity", {}),
])
@pytest.mark.parametrize("value", ["", " \t\n", None, 1, True])
def test_invalid_target_labels(model, field, base, value):
    with pytest.raises(ValidationError):
        model(**base, **{field: value})


@pytest.mark.parametrize("payload", [
    {"source_activity": "A", "target_activity": "B"},
    {"activity": "A"},
    {"target_type": "transition", "source_activity": "A"},
    {"target_type": "transition", "target_activity": "B"},
    {"target_type": "transition", "source_activity": "A", "target_activity": "B", "activity": "C"},
    {"target_type": "activity", "source_activity": "A", "target_activity": "B"},
    {"target_type": "activity", "activity": "A", "station_id": "M1"},
    {"target_type": "workstation", "station_id": "M1"},
    {"target_type": "resource", "resource_id": "M1"},
    {"target_type": "TRANSITION", "source_activity": "A", "target_activity": "B"},
    {"target_type": None, "activity": "A"},
    {"target_type": "activity"},
])
def test_invalid_discriminated_target(payload):
    with pytest.raises(ValidationError):
        TARGET_ADAPTER.validate_python(payload)


@pytest.mark.parametrize("model,payload", [
    (TransitionTarget, {"target_type": "activity", "source_activity": "A", "target_activity": "B"}),
    (ActivityTarget, {"target_type": "transition", "activity": "A"}),
])
def test_direct_constructor_rejects_wrong_target_kind(model, payload):
    with pytest.raises(ValidationError):
        model(**payload)


@pytest.mark.parametrize("payload,model", [
    ({"target_type": "transition", "source_activity": "A", "target_activity": "B"}, TransitionTarget),
    ({"target_type": "activity", "activity": "A"}, ActivityTarget),
])
def test_discriminated_target_selects_exact_type(payload, model):
    assert type(TARGET_ADAPTER.validate_python(payload)) is model


def test_target_schema_discriminator():
    schema = TARGET_ADAPTER.json_schema()
    assert schema["discriminator"]["propertyName"] == "target_type"
    assert set(schema["discriminator"]["mapping"]) == {"transition", "activity"}
    assert len(schema["oneOf"]) == 2
