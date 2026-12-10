"""Resource grouping domain model tests for WP-M2-05."""

import runpy

from pathlib import Path

import pytest

from pydantic import ValidationError

from core.models.mining import (
    ResourceFrequency,
    ResourceGroupingResult,
    ResourceObservation,
)


SHARED = runpy.run_path(
    str(
        Path(__file__).with_name(
            "test_mining_models.py"
        )
    )
)


def observation(index, case="0007"):

    return {
        "source_event_index": index,
        "case_id": case,
    }


def support(
    eligible,
    denominator,
    cases,
    status="partial",
):

    return SHARED["support_payload"](
        unit="event",
        eligible=eligible,
        denominator=denominator,
        cases=cases,
        status=status,
        limitations=(
            ()
            if status == "available"
            else ("Restricted resource evidence.",)
        ),
    )


def grouping_payload():

    provenance = SHARED["provenance_payload"]()

    provenance["algorithm_id"] = "resource-grouping"

    return {
        "provenance": provenance,
        "support": support(4, 5, 2),
        "resource_role": "machine",
        "event_count": 5,
        "case_count": 3,
        "identified_event_count": 4,
        "resources": [
            {
                "resource_id": "M001",
                "observations": [
                    observation(0),
                    observation(1),
                ],
            },
            {
                "resource_id": "M002",
                "observations": [
                    observation(2),
                    observation(3, "0008"),
                ],
            },
        ],
    }


# =========================================================
# ATOMIC RESOURCE EVIDENCE
# =========================================================


def test_resource_observation_preserves_case_identity():

    result = ResourceObservation(
        case_id="0007",
        source_event_index=9,
    )

    assert result.case_id == "0007"

    assert result.source_event_index == 9


@pytest.mark.parametrize(
    "index",
    [-1, True, 1.0, "1"],
)
def test_invalid_resource_observation_index(index):

    with pytest.raises(ValidationError):

        ResourceObservation(
            case_id="0007",
            source_event_index=index,
        )


def test_resource_frequency_preserves_identity():

    result = ResourceFrequency(
        resource_id=" 0007 ",
        observations=[
            observation(0),
            observation(5),
            observation(17, "0008"),
        ],
    )

    assert result.resource_id == " 0007 "

    assert result.observation_count == 3

    assert result.distinct_case_count == 2


@pytest.mark.parametrize(
    "observations",
    [
        [],
        [observation(0), observation(0)],
        [observation(5), observation(1)],
    ],
)
def test_invalid_resource_frequency_observations(
    observations,
):

    with pytest.raises(ValidationError):

        ResourceFrequency(
            resource_id="M001",
            observations=observations,
        )


def test_blank_resource_identity_rejected():

    with pytest.raises(ValidationError):

        ResourceFrequency(
            resource_id=" ",
            observations=[observation(0)],
        )


# =========================================================
# VALID GROUPING RESULTS
# =========================================================


def test_partial_resource_grouping():

    result = ResourceGroupingResult.model_validate(
        grouping_payload()
    )

    assert result.resource_count == 2

    assert result.event_count == 5

    assert result.identified_event_count == 4

    assert result.unidentified_event_count == 1

    assert result.identification_ratio == 0.8

    assert result.support.coverage_ratio == 0.8

    assert result.support.evidence_status == "partial"

    assert sum(
        item.observation_count
        for item in result.resources
    ) == 4


def test_complete_resource_grouping():

    payload = grouping_payload()

    payload.update({
        "event_count": 4,
        "case_count": 2,
        "support": support(
            4, 4, 2, "available"
        ),
    })

    result = ResourceGroupingResult.model_validate(payload)

    assert result.identification_ratio == 1.0

    assert result.support.coverage_ratio == 1.0

    assert result.unidentified_event_count == 0


def test_distinct_cases_are_not_summed_across_resources():

    result = ResourceGroupingResult.model_validate(
        grouping_payload()
    )

    assert sum(
        item.distinct_case_count
        for item in result.resources
    ) == 3

    assert result.support.distinct_case_count == 2


@pytest.mark.parametrize(
    ("role", "identified"),
    [
        (None, 5),
        ("unrecognized-role", 4),
        ("machine", 0),
    ],
)
def test_unavailable_grouping_preserves_identification(
    role,
    identified,
):

    payload = grouping_payload()

    payload.update({
        "resource_role": role,
        "identified_event_count": identified,
        "resources": [],
        "support": support(
            0, 5, 0, "unavailable"
        ),
    })

    result = ResourceGroupingResult.model_validate(payload)

    assert result.resource_count == 0

    assert result.identified_event_count == identified

    assert result.identification_ratio == identified / 5

    assert result.support.coverage_ratio == 0.0

    assert result.support.evidence_status == "unavailable"


def test_identification_completeness_is_not_eligibility():

    payload = grouping_payload()

    payload.update({
        "resource_role": None,
        "identified_event_count": 5,
        "resources": [],
        "support": support(
            0, 5, 0, "unavailable"
        ),
    })

    result = ResourceGroupingResult.model_validate(payload)

    assert result.identification_ratio == 1.0

    assert result.support.coverage_ratio == 0.0


# =========================================================
# NEGATIVE POPULATION INVARIANTS
# =========================================================


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        (
            {"case_count": 6},
            "Case count exceeds event count",
        ),
        (
            {"identified_event_count": 6},
            "Identified observations exceed",
        ),
        (
            {"identified_event_count": 3},
            "must include all admissible",
        ),
        (
            {"identified_event_count": 5},
            "must include all admissible",
        ),
        (
            {"resource_role": None},
            "require a declared role",
        ),
        (
            {"resource_role": " "},
            None,
        ),
        (
            {
                "support": support(
                    4, 6, 2
                ),
            },
            "must use the full event population",
        ),
        (
            {
                "support": support(
                    4, None, 2
                ),
            },
            "must use the full event population",
        ),
        (
            {"resources": []},
            "does not conserve eligible observations",
        ),
        (
            {
                "support": support(
                    4, 5, 3
                ),
            },
            "does not match contributing cases",
        ),
        (
            {"case_count": 1},
            "contributing cases exceed total cases",
        ),
        (
            {"case_count": 4},
            "evidence exceeds the event population",
        ),
    ],
)
def test_inconsistent_resource_grouping(changes, error):

    payload = grouping_payload()

    payload.update(changes)

    with pytest.raises(
        ValidationError,
        match=error,
    ):

        ResourceGroupingResult.model_validate(payload)


def test_duplicate_resource_identity_rejected():

    payload = grouping_payload()

    payload["resources"][1]["resource_id"] = "M001"

    with pytest.raises(
        ValidationError,
        match="Duplicate resource grouping target",
    ):

        ResourceGroupingResult.model_validate(payload)


def test_source_observation_cannot_belong_to_two_resources():

    payload = grouping_payload()

    payload["resources"][1]["observations"][0][
        "source_event_index"
    ] = 1

    with pytest.raises(
        ValidationError,
        match="Source observation reused across resources",
    ):

        ResourceGroupingResult.model_validate(payload)


def test_unavailable_grouping_cannot_contain_observations():

    payload = grouping_payload()

    payload["support"] = support(
        0, 5, 0, "unavailable"
    )

    with pytest.raises(
        ValidationError,
        match="does not conserve eligible observations",
    ):

        ResourceGroupingResult.model_validate(payload)


def test_resource_grouping_requires_event_view():

    payload = grouping_payload()

    payload["provenance"]["view"] = (
        "resolved_occurrence"
    )

    with pytest.raises(
        ValidationError,
        match="requires the canonical event view",
    ):

        ResourceGroupingResult.model_validate(payload)


def test_resource_grouping_requires_event_unit():

    payload = grouping_payload()

    payload["support"]["coverage"]["unit"] = (
        "occurrence"
    )

    with pytest.raises(
        ValidationError,
        match="requires event-level evidence",
    ):

        ResourceGroupingResult.model_validate(payload)


# =========================================================
# SERIALIZATION AND IMMUTABILITY
# =========================================================


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (
            ResourceObservation,
            observation(0),
        ),
        (
            ResourceFrequency,
            grouping_payload()["resources"][0],
        ),
        (
            ResourceGroupingResult,
            grouping_payload(),
        ),
    ],
)
def test_resource_models_round_trip(model, payload):

    result = model.model_validate(payload)

    serialized = result.model_dump_json()

    restored = model.model_validate_json(serialized)

    assert restored == result

    assert restored.model_dump_json() == serialized

    field = next(iter(payload))

    with pytest.raises(ValidationError):

        setattr(
            result,
            field,
            getattr(result, field),
        )


def test_resource_observations_are_immutable():

    result = ResourceGroupingResult.model_validate(
        grouping_payload()
    )

    with pytest.raises(ValidationError):

        result.resources[0].observations[0].case_id = (
            "modified"
        )
