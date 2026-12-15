"""End-to-end deterministic frequency DFG verification."""

import csv
import io
import runpy

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from pydantic import ValidationError

from core.mining import frequency_dfg

from core.mining.context import (
    prepare_mining_context,
)

from core.mining.pm4py_adapter import (
    InvalidDiscoveryResultError,
    MiningExecutionError,
)

from core.models.capabilities import (
    Capability,
    CapabilityReport,
)

from core.models.mining import FrequencyDFG

from core.models.mining_outcomes import AnalysisOutcome

from core.services.quality_service import (
    assess_quality_and_capabilities,
)


ROOT = Path(__file__).resolve().parents[2]

T0 = "2026-10-01T08:00:00Z"

T1 = "2026-10-01T09:00:00Z"

T2 = "2026-10-01T10:00:00Z"

CAPABILITY_REF = "synthetic-dfg-capability-report"


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(
            ROOT
            / "tests"
            / "integration"
            / "test_ingestion_acceptance.py"
        )
    )


def ingest_rows(helpers, rows):

    buffer = io.StringIO(newline="")

    writer = csv.writer(
        buffer,
        lineterminator="\n",
    )

    writer.writerow((
        "case_id",
        "activity",
        "timestamp",
    ))

    writer.writerows(rows)

    source = buffer.getvalue().encode("utf-8")

    mapping = helpers["make_mapping"](
        source,
        source_format="csv",
        semantics="completion",
    )

    service = helpers["make_service"](mapping)

    return service.ingest(
        source,
        mapping,
        authorization_ref=helpers["AUTH_REF"],
        quality_report_ref=helpers["QUALITY_REF"],
    )


def assess(ingestion):

    assert ingestion.is_successful, (
        ingestion.diagnostics.model_dump_json()
    )

    return assess_quality_and_capabilities(
        ingestion,
        capability_report_ref=CAPABILITY_REF,
    )


def prepare(helpers, rows):

    ingestion = ingest_rows(helpers, rows)

    quality = assess(ingestion)

    return prepare_mining_context(
        ingestion,
        quality.capability_report,
    )


REFERENCE_ROWS = (
    ("0001", "A", T0),
    ("0001", "B", T1),
    ("0001", "A", T2),
    ("0002", "A", T0),
    ("0002", "B", T1),
    ("0003", "C", T0),
)


@pytest.fixture
def reference_ingestion(helpers):

    return ingest_rows(
        helpers,
        REFERENCE_ROWS,
    )


@pytest.fixture
def reference_context(reference_ingestion):

    quality = assess(reference_ingestion)

    return prepare_mining_context(
        reference_ingestion,
        quality.capability_report,
    )


def analyze(context):

    return frequency_dfg.analyze_frequency_dfg(
        context
    )


def transitions(result):

    return {
        item.transition: item.count
        for item in result.transitions
    }


def activities(entries):

    return {
        item.activity: item.count
        for item in entries
    }


# =========================================================
# VERIFIED END-TO-END ANALYSIS
# =========================================================


def test_reference_frequency_dfg(reference_context):

    result = analyze(reference_context)

    assert result.event_count == 6

    assert result.case_count == 3

    assert result.adjacent_pair_count == 3

    assert activities(result.activities) == {
        "A": 3,
        "B": 2,
        "C": 1,
    }

    assert transitions(result) == {
        ("A", "B"): 2,
        ("B", "A"): 1,
    }

    assert activities(result.start_activities) == {
        "A": 2,
        "C": 1,
    }

    assert activities(result.end_activities) == {
        "A": 1,
        "B": 1,
        "C": 1,
    }

    assert result.support.eligible_count == 3

    assert result.support.denominator == 3

    assert result.support.distinct_case_count == 2

    assert result.support.coverage_ratio == 1.0

    assert result.support.evidence_status == "available"


def test_original_assessment_is_preserved(
    reference_context,
):

    original = reference_context.assessment_for(
        Capability.FREQUENCY_DFG
    )

    result = analyze(reference_context)

    assert result.support.coverage == original.coverage

    assert (
        result.support.evidence_status
        == original.evidence_status
    )

    assert result.support.limitations == (
        original.limitations
    )

    assert original.implementation_status == (
        "not_implemented"
    )


def test_dfg_provenance(reference_context):

    result = analyze(reference_context)

    provenance = result.provenance

    context = reference_context.mapping_context

    assert provenance.view == "canonical_event"

    assert provenance.algorithm_id == (
        "frequency-dfg"
    )

    assert provenance.algorithm_version == (
        "0.1.0"
    )

    assert provenance.canonical_log_sha256 == (
        context.canonical_log_sha256
    )

    assert provenance.mapping_revision_fingerprint == (
        context.revision_fingerprint
    )

    assert provenance.capability_report_ref == (
        CAPABILITY_REF
    )

    assert provenance.quality_provenance == (
        reference_context.capability_report.provenance
    )


def test_case_boundaries_are_preserved(helpers):

    context = prepare(
        helpers,
        [
            ("0001", "A", T0),
            ("0002", "X", T0),
            ("0001", "B", T1),
            ("0002", "Y", T1),
        ],
    )

    result = analyze(context)

    assert transitions(result) == {
        ("A", "B"): 1,
        ("X", "Y"): 1,
    }

    assert result.support.distinct_case_count == 2


def test_singleton_only_dfg(helpers):

    context = prepare(
        helpers,
        [
            ("0001", "A", T0),
            ("0002", "B", T1),
            ("0003", "A", T2),
        ],
    )

    result = analyze(context)

    assert result.event_count == 3

    assert result.case_count == 3

    assert result.transitions == ()

    assert result.support.eligible_count == 0

    assert result.support.denominator == 0

    assert result.support.distinct_case_count == 0

    assert result.support.coverage_ratio is None

    assert result.support.evidence_status == (
        "unavailable"
    )

    assert activities(result.activities) == {
        "A": 2,
        "B": 1,
    }

    assert result.start_activities == result.activities

    assert result.end_activities == result.activities


def test_timestamp_ties_preserve_qualitative_limitations(
    helpers,
):

    context = prepare(
        helpers,
        [
            ("0001", "Z", T0),
            ("0001", "A", T0),
            ("0001", "B", T1),
        ],
    )

    result = analyze(context)

    assert transitions(result) == {
        ("Z", "A"): 1,
        ("A", "B"): 1,
    }

    assert result.support.evidence_status == "partial"

    assert result.support.coverage_ratio == 1.0

    assert result.support.limitations == (
        context.assessment_for(
            Capability.FREQUENCY_DFG
        ).limitations
    )

    assert result.support.limitations


def test_potential_duplicates_are_retained(helpers):

    context = prepare(
        helpers,
        [
            ("0001", "A", T0),
            ("0001", "A", T0),
            ("0001", "B", T1),
        ],
    )

    result = analyze(context)

    assert result.event_count == 3

    assert transitions(result) == {
        ("A", "A"): 1,
        ("A", "B"): 1,
    }

    assert result.support.eligible_count == 2

    assert result.support.evidence_status == "partial"

    assert result.support.coverage_ratio == 1.0


def test_extreme_timestamps_remain_discoverable(helpers):

    context = prepare(
        helpers,
        [
            (
                "0001",
                "A",
                "0001-01-01T00:00:00.000000Z",
            ),
            (
                "0001",
                "B",
                "9999-12-31T23:59:59.999999Z",
            ),
        ],
    )

    result = analyze(context)

    assert transitions(result) == {
        ("A", "B"): 1,
    }

    assert result.support.coverage_ratio == 1.0


# =========================================================
# CONTEXT CONSISTENCY
# =========================================================


def test_context_preserves_inherited_objects(
    reference_ingestion,
):

    quality = assess(reference_ingestion)

    context = prepare_mining_context(
        reference_ingestion,
        quality.capability_report,
    )

    assert context.log is (
        reference_ingestion.canonical_log
    )

    assert context.mapping_context is (
        reference_ingestion.mapping_context
    )

    assert context.capability_report is (
        quality.capability_report
    )


def test_non_ingestion_input_is_rejected(
    reference_context,
):

    with pytest.raises(
        TypeError,
        match="Expected an IngestionResult",
    ):

        prepare_mining_context(
            None,
            reference_context.capability_report,
        )


def test_non_capability_report_is_rejected(
    reference_ingestion,
):

    with pytest.raises(
        TypeError,
        match="Expected a CapabilityReport",
    ):

        prepare_mining_context(
            reference_ingestion,
            {},
        )


def test_rejected_ingestion_cannot_be_analyzed(
    helpers,
    reference_context,
):

    rejected = ingest_rows(helpers, [])

    assert not rejected.is_successful

    with pytest.raises(
        ValueError,
        match="requires successful ingestion",
    ):

        prepare_mining_context(
            rejected,
            reference_context.capability_report,
        )


def test_missing_mapping_context_is_rejected(
    reference_ingestion,
    reference_context,
):

    modified = reference_ingestion.model_copy(
        update={"mapping_context": None}
    )

    with pytest.raises(
        ValueError,
        match="requires a verified mapping context",
    ):

        prepare_mining_context(
            modified,
            reference_context.capability_report,
        )


def test_inconsistent_log_fingerprint_is_rejected(
    reference_ingestion,
    reference_context,
):

    modified_context = (
        reference_ingestion.mapping_context.model_copy(
            update={
                "canonical_log_sha256": "f" * 64,
            }
        )
    )

    modified = reference_ingestion.model_copy(
        update={
            "mapping_context": modified_context,
        }
    )

    with pytest.raises(ValueError):

        prepare_mining_context(
            modified,
            reference_context.capability_report,
        )


def test_report_from_different_source_is_rejected(
    helpers,
    reference_context,
):

    different = ingest_rows(
        helpers,
        [
            ("0001", "X", T0),
            ("0001", "Y", T1),
        ],
    )

    assert different.is_successful

    with pytest.raises(
        ValueError,
        match="provenance differs from ingestion",
    ):

        prepare_mining_context(
            different,
            reference_context.capability_report,
        )


def test_unknown_capability_lookup(reference_context):

    with pytest.raises(KeyError):

        reference_context.assessment_for("unknown")


def test_context_is_immutable(reference_context):

    with pytest.raises(FrozenInstanceError):

        reference_context.log = None


def test_non_context_input_is_rejected():

    with pytest.raises(
        TypeError,
        match="Expected a prepared MiningContext",
    ):

        analyze(None)


# =========================================================
# ASSESSMENT CONSISTENCY
# =========================================================


def modified_report(context, **changes):

    payload = context.capability_report.model_dump(
        mode="python"
    )

    for assessment in payload["assessments"]:

        if assessment["capability"] == (
            Capability.FREQUENCY_DFG
        ):

            assessment.update(changes)

    return CapabilityReport.model_validate(payload)


def test_frequency_dfg_requires_explicit_coverage(
    reference_ingestion,
    reference_context,
):

    report = modified_report(
        reference_context,
        coverage=None,
    )

    context = prepare_mining_context(
        reference_ingestion,
        report,
    )

    with pytest.raises(
        ValueError,
        match="requires explicit evidence coverage",
    ):

        analyze(context)


def test_inconsistent_coverage_cannot_produce_valid_dfg(
    reference_ingestion,
    reference_context,
):

    report = modified_report(
        reference_context,
        coverage={
            "unit": "adjacent_pair",
            "eligible_count": 4,
            "denominator": 4,
        },
    )

    context = prepare_mining_context(
        reference_ingestion,
        report,
    )

    with pytest.raises(
        ValidationError,
        match="must describe the full population",
    ):

        analyze(context)


def test_wrong_evidence_unit_cannot_produce_valid_dfg(
    reference_ingestion,
    reference_context,
):

    report = modified_report(
        reference_context,
        coverage={
            "unit": "event",
            "eligible_count": 3,
            "denominator": 3,
        },
    )

    context = prepare_mining_context(
        reference_ingestion,
        report,
    )

    with pytest.raises(
        ValidationError,
        match="Incompatible structural evidence unit",
    ):

        analyze(context)


# =========================================================
# EXECUTION REPORT COMPATIBILITY
# =========================================================


def test_frequency_dfg_can_form_completed_outcome(
    reference_ingestion,
    reference_context,
):

    # Synthetic implementation projection for this test only.
    # The actual implementation inventory belongs to WP-M2-05.11.

    report = modified_report(
        reference_context,
        implementation_status="implemented",
    )

    payload = report.model_dump(mode="python")

    payload["capability_report_ref"] = (
        "synthetic-execution-report"
    )

    report = CapabilityReport.model_validate(payload)

    context = prepare_mining_context(
        reference_ingestion,
        report,
    )

    result = analyze(context)

    outcome = AnalysisOutcome(
        assessment=context.assessment_for(
            Capability.FREQUENCY_DFG
        ),
        status="completed",
        result=result,
    )

    assert outcome.is_completed

    assert outcome.result == result

    assert result.provenance.capability_report_ref == (
        "synthetic-execution-report"
    )

    assert reference_context.assessment_for(
        Capability.FREQUENCY_DFG
    ).implementation_status == "not_implemented"


# =========================================================
# FAILURE PROPAGATION
# =========================================================


@pytest.mark.parametrize(
    "error_type",
    [
        MiningExecutionError,
        InvalidDiscoveryResultError,
        MemoryError,
    ],
)
def test_discovery_errors_are_not_hidden(
    monkeypatch,
    reference_context,
    error_type,
):

    def fail(log):

        raise error_type("Synthetic injected failure")

    monkeypatch.setattr(
        frequency_dfg,
        "discover_frequency_dfg",
        fail,
    )

    with pytest.raises(error_type):

        analyze(reference_context)


# =========================================================
# REPRODUCIBILITY
# =========================================================


def test_frequency_dfg_is_reproducible(
    reference_context,
):

    log_before = (
        reference_context.log.model_dump_json()
    )

    report_before = (
        reference_context.capability_report.model_dump_json()
    )

    first = analyze(reference_context)

    second = analyze(reference_context)

    assert first == second

    assert (
        first.model_dump_json()
        == second.model_dump_json()
    )

    assert (
        reference_context.log.model_dump_json()
        == log_before
    )

    assert (
        reference_context.capability_report.model_dump_json()
        == report_before
    )


def test_frequency_dfg_json_round_trip(
    reference_context,
):

    result = analyze(reference_context)

    serialized = result.model_dump_json()

    restored = FrequencyDFG.model_validate_json(
        serialized
    )

    assert restored == result

    assert restored.model_dump_json() == serialized

    with pytest.raises(ValidationError):

        restored.event_count = 999
