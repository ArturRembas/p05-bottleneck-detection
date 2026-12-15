"""Source-evidence verification and analytical fault injection."""

import runpy

from datetime import timedelta
from pathlib import Path

import pytest

from core.mining import pm4py_adapter

from core.mining.capability_projection import (
    project_execution_capabilities,
)

from core.mining.context import prepare_mining_context

from core.mining.registry import (
    EVENT_ALGORITHMS,
    OCCURRENCE_ALGORITHMS,
)

from core.mining.result_verification import (
    InvalidAnalyticalResultError,
    SourceEvidenceVerifier,
)

from core.mining.temporal_context import (
    prepare_temporal_mining_context,
)

from core.models.capabilities import Capability

from core.services import mining_service

from core.services.quality_service import (
    assess_quality_and_capabilities,
)


HERE = Path(__file__).resolve().parent

MS = runpy.run_path(
    str(HERE / "test_mining_service.py")
)

RG = MS["RG"]

run = MS["run"]

replace_algorithm = MS["replace_algorithm"]

assert_isolated_failure = MS["assert_isolated_failure"]

ORIGINAL_REF = MS["ORIGINAL_REF"]
EXECUTION_REF = MS["EXECUTION_REF"]


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


@pytest.fixture
def ingestion(helpers):

    # One correlated occurrence represented by three
    # canonical observations, attributed to one resource.

    return RG["lifecycle_ingestion"](helpers)


def prepare_verifier(ingestion):

    quality = assess_quality_and_capabilities(
        ingestion,
        capability_report_ref=ORIGINAL_REF,
    )

    execution = project_execution_capabilities(
        quality.capability_report,
        execution_capability_report_ref=EXECUTION_REF,
    )

    mining = prepare_mining_context(
        ingestion,
        execution,
    )

    temporal = prepare_temporal_mining_context(
        mining,
        quality,
    )

    return SourceEvidenceVerifier(
        mining,
        temporal,
    )


def replace_text(value, old, new):

    if isinstance(value, dict):

        return {
            key: replace_text(item, old, new)
            for key, item in value.items()
        }

    if isinstance(value, tuple):

        return tuple(
            replace_text(item, old, new)
            for item in value
        )

    if isinstance(value, list):

        return [
            replace_text(item, old, new)
            for item in value
        ]

    if isinstance(value, str) and value == old:

        return new

    return value


MUTATIONS = (
    (
        Capability.FREQUENCY_DFG,
        "Welding",
        "DifferentActivity",
    ),
    (
        Capability.PROCESS_VARIANTS,
        "Welding",
        "DifferentActivity",
    ),
    (
        Capability.OBSERVED_REPETITIONS,
        "Welding",
        "DifferentActivity",
    ),
    (
        Capability.INTER_EVENT_GAPS,
        "Welding",
        "DifferentActivity",
    ),
    (
        Capability.OBSERVED_CASE_SPAN,
        "0001",
        "9999",
    ),
    (
        Capability.PROCESSING_DURATION,
        "0001",
        "9999",
    ),
    (
        Capability.QUEUE_WAITING_TIME,
        "0001",
        "9999",
    ),
    (
        Capability.RESOURCE_GROUPING,
        "M01",
        "M99",
    ),
)


IMPLEMENTED = tuple(
    capability
    for capability in Capability
    if (
        capability in EVENT_ALGORITHMS
        or capability in OCCURRENCE_ALGORITHMS
    )
)


# =========================================================
# VALID SOURCE INVENTORIES
# =========================================================


@pytest.mark.parametrize("capability", IMPLEMENTED)
def test_valid_algorithm_result_matches_source(
    ingestion,
    capability,
):

    verifier = prepare_verifier(ingestion)

    result = run(ingestion).mining_result

    outcome = result.outcome_for(capability)

    assert outcome.is_completed

    verified = verifier.verify(
        capability,
        outcome.result,
    )

    assert verified == outcome.result


# =========================================================
# INTERNALLY VALID BUT SOURCE-INCONSISTENT RESULTS
# =========================================================


@pytest.mark.parametrize(
    ("capability", "old", "new"),
    MUTATIONS,
)
def test_source_inconsistent_result_is_rejected(
    ingestion,
    capability,
    old,
    new,
):

    verifier = prepare_verifier(ingestion)

    original = run(ingestion).mining_result.outcome_for(
        capability
    ).result

    payload = replace_text(
        original.model_dump(mode="python"),
        old,
        new,
    )

    # Establish that the altered result remains valid
    # under the ordinary domain-model validators.

    altered = type(original).model_validate(payload)

    assert altered != original

    with pytest.raises(InvalidAnalyticalResultError):

        verifier.verify(
            capability,
            altered,
        )


@pytest.mark.parametrize(
    ("capability", "old", "new"),
    MUTATIONS,
)
def test_source_verification_failure_is_isolated(
    monkeypatch,
    ingestion,
    capability,
    old,
    new,
):

    baseline = run(ingestion).mining_result

    original = baseline.outcome_for(
        capability
    ).result

    altered = type(original).model_validate(
        replace_text(
            original.model_dump(mode="python"),
            old,
            new,
        )
    )

    assert altered != original

    replace_algorithm(
        monkeypatch,
        capability,
        lambda context: altered,
    )

    output = run(ingestion).mining_result

    assert_isolated_failure(
        output,
        capability,
        "invalid_analytical_result",
    )

    for other in Capability:

        if other != capability:

            assert output.outcome_for(other) == (
                baseline.outcome_for(other)
            )

    assert output.original_capability_report == (
        baseline.original_capability_report
    )

    assert output.execution_capability_report == (
        baseline.execution_capability_report
    )


# =========================================================
# TIMESTAMPS WITH UNCHANGED NUMERICAL DURATIONS
# =========================================================


def test_shifted_gap_timestamps_are_rejected(ingestion):

    verifier = prepare_verifier(ingestion)

    original = run(ingestion).mining_result.outcome_for(
        Capability.INTER_EVENT_GAPS
    ).result

    payload = original.model_dump(mode="python")

    for target in payload["transitions"]:

        for gap in target["evidence"]:

            gap["source_timestamp"] += timedelta(seconds=1)

            gap["target_timestamp"] += timedelta(seconds=1)

    altered = type(original).model_validate(payload)

    assert tuple(
        item.statistics
        for item in altered.transitions
    ) == tuple(
        item.statistics
        for item in original.transitions
    )

    with pytest.raises(
        InvalidAnalyticalResultError,
        match="Gap evidence differs",
    ):

        verifier.verify(
            Capability.INTER_EVENT_GAPS,
            altered,
        )


def test_shifted_case_span_timestamps_are_rejected(
    ingestion,
):

    verifier = prepare_verifier(ingestion)

    original = run(ingestion).mining_result.outcome_for(
        Capability.OBSERVED_CASE_SPAN
    ).result

    payload = original.model_dump(mode="python")

    for span in payload["spans"]:

        span["first_timestamp"] += timedelta(seconds=1)

        span["last_timestamp"] += timedelta(seconds=1)

    altered = type(original).model_validate(payload)

    assert altered.statistics == original.statistics

    with pytest.raises(
        InvalidAnalyticalResultError,
        match="Case-span endpoints differ",
    ):

        verifier.verify(
            Capability.OBSERVED_CASE_SPAN,
            altered,
        )


# =========================================================
# PROVENANCE AND MODEL REVALIDATION
# =========================================================


def test_different_mapping_fingerprint_is_rejected(
    monkeypatch,
    ingestion,
):

    capability = Capability.FREQUENCY_DFG

    original = run(ingestion).mining_result.outcome_for(
        capability
    ).result

    payload = original.model_dump(mode="python")

    payload["provenance"]["mapping_revision_fingerprint"] = (
        "f" * 64
    )

    altered = type(original).model_validate(payload)

    assert altered.provenance != original.provenance

    replace_algorithm(
        monkeypatch,
        capability,
        lambda context: altered,
    )

    result = run(ingestion).mining_result

    assert_isolated_failure(
        result,
        capability,
        "invalid_analytical_result",
    )


def test_invalid_model_copy_is_revalidated(
    monkeypatch,
    ingestion,
):

    capability = Capability.FREQUENCY_DFG

    original = run(ingestion).mining_result.outcome_for(
        capability
    ).result

    altered = original.model_copy(
        update={"event_count": 999}
    )

    replace_algorithm(
        monkeypatch,
        capability,
        lambda context: altered,
    )

    result = run(ingestion).mining_result

    assert_isolated_failure(
        result,
        capability,
        "invalid_analytical_result",
    )


# =========================================================
# VERIFICATION INDEX REUSE AND INDEPENDENCE
# =========================================================


def test_verification_index_is_prepared_once(
    monkeypatch,
    ingestion,
):

    original = mining_service.SourceEvidenceVerifier

    counts = {
        "constructed": 0,
        "verified": 0,
    }

    class InstrumentedVerifier(original):

        def __init__(self, *args, **kwargs):

            counts["constructed"] += 1

            super().__init__(*args, **kwargs)

        def verify(self, *args, **kwargs):

            counts["verified"] += 1

            return super().verify(*args, **kwargs)

    monkeypatch.setattr(
        mining_service,
        "SourceEvidenceVerifier",
        InstrumentedVerifier,
    )

    output = run(ingestion)

    assert not output.mining_result.has_failures

    assert counts == {
        "constructed": 1,
        "verified": 8,
    }


def test_verifier_does_not_repeat_pm4py_discovery(
    monkeypatch,
    ingestion,
):

    result = run(ingestion).mining_result

    verifier = prepare_verifier(ingestion)

    def unexpected_call(*args, **kwargs):

        pytest.fail(
            "Source verifier unexpectedly invoked PM4Py"
        )

    for name in (
        "discover_dfg",
        "discover_performance_dfg",
        "get_variants",
    ):

        monkeypatch.setattr(
            pm4py_adapter.pm4py,
            name,
            unexpected_call,
        )

    for capability in IMPLEMENTED:

        outcome = result.outcome_for(capability)

        assert verifier.verify(
            capability,
            outcome.result,
        ) == outcome.result
