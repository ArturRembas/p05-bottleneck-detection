"""Local qualitative limitation integrity regression tests.

An internally valid result must not alter, omit or invent
qualitative restrictions derived from prepared evidence.
"""

import runpy

from pathlib import Path

import pytest

from core.mining.result_verification import (
    InvalidAnalyticalResultError,
)

from core.models.capabilities import Capability


HERE = Path(__file__).resolve().parent

SV = runpy.run_path(
    str(HERE / "test_source_evidence_verification.py")
)

RG = SV["RG"]
TC = RG["TC"]

PD = runpy.run_path(
    str(HERE / "test_processing_duration.py")
)

run = SV["run"]

prepare_verifier = SV["prepare_verifier"]

replace_algorithm = SV["replace_algorithm"]

assert_isolated_failure = SV["assert_isolated_failure"]


METRICS = (
    Capability.PROCESSING_DURATION,
    Capability.QUEUE_WAITING_TIME,
)


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


@pytest.fixture
def invalid_start(helpers):

    return TC["lifecycle_ingestion"](
        helpers,
        invalid_redundant=True,
    )


@pytest.fixture
def mixed(helpers):

    return PD["lifecycle"](
        helpers,
        [
            (
                "0001", "Welding", PD["QUEUE"],
                "W01", "queue_entry", "",
            ),
            (
                "0001", "Welding", PD["START"],
                "W01", "start", "",
            ),
            (
                "0001", "Welding", PD["COMPLETE"],
                "W01", "complete", "invalid-start",
            ),
            (
                "0002", "Welding", PD["COMPLETE"],
                "W02", "complete", "",
            ),
        ],
    )


def alter_local_limitations(result, operation):

    payload = result.model_dump(mode="python")

    target, = payload["activities"]

    limitations = tuple(
        target["support"]["limitations"]
    )

    assert limitations

    if operation == "replace":

        modified = (
            "Unrelated synthetic limitation.",
        )

    elif operation == "append":

        modified = (
            *limitations,
            "Artificial additional restriction.",
        )

    elif operation == "remove-first":

        assert len(limitations) >= 2

        modified = limitations[1:]

    elif operation == "remove-last":

        assert len(limitations) >= 2

        modified = limitations[:-1]

    elif operation == "duplicate":

        modified = (
            *limitations,
            limitations[0],
        )

    elif operation == "reverse":

        assert len(limitations) >= 2

        modified = tuple(reversed(limitations))

    else:

        pytest.fail("Unknown mutation")

    assert modified != limitations

    target["support"]["limitations"] = modified

    # The altered result must remain internally valid.
    # Otherwise the test would exercise only model validation.

    altered = type(result).model_validate(payload)

    before, = result.activities

    after, = altered.activities

    assert altered.support == result.support

    assert after.statistics == before.statistics

    assert after.evidence == before.evidence

    assert after.support.coverage == before.support.coverage

    assert after.support.evidence_status == (
        before.support.evidence_status
    )

    assert after.support.distinct_case_count == (
        before.support.distinct_case_count
    )

    assert after.support.limitations != (
        before.support.limitations
    )

    return altered


@pytest.mark.parametrize("capability", METRICS)
@pytest.mark.parametrize(
    ("profile", "operation"),
    [
        ("invalid_start", "replace"),
        ("invalid_start", "append"),
        ("mixed", "remove-first"),
        ("mixed", "remove-last"),
        ("mixed", "duplicate"),
        ("mixed", "reverse"),
    ],
)
def test_local_limitations_must_match_prepared_evidence(
    request,
    monkeypatch,
    capability,
    profile,
    operation,
):

    ingestion = request.getfixturevalue(profile)

    baseline = run(ingestion).mining_result

    original = baseline.outcome_for(
        capability
    ).result

    target, = original.activities

    assert target.support.evidence_status == "partial"

    assert target.support.eligible_count == 1

    expected_denominator = (
        2 if profile == "mixed" else 1
    )

    assert target.support.denominator == (
        expected_denominator
    )

    verifier = prepare_verifier(ingestion)

    assert verifier.verify(
        capability,
        original,
    ) == original

    altered = alter_local_limitations(
        original,
        operation,
    )

    # Direct verification must reject the altered
    # qualitative restriction inventory.

    with pytest.raises(
        InvalidAnalyticalResultError,
        match="(?i)local occurrence limitations",
    ):

        verifier.verify(
            capability,
            altered,
        )

    # The application service must isolate the invalid
    # result without discarding independent analyses.

    replace_algorithm(
        monkeypatch,
        capability,
        lambda context: altered,
    )

    integrated = run(ingestion).mining_result

    assert_isolated_failure(
        integrated,
        capability,
        "invalid_analytical_result",
    )

    for other in Capability:

        if other != capability:

            assert integrated.outcome_for(other) == (
                baseline.outcome_for(other)
            )
