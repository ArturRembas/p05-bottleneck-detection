"""End-to-end resource grouping verification."""

import csv
import io
import runpy

from pathlib import Path

import pytest

from pydantic import ValidationError

from core.mining import pm4py_adapter

from core.mining.context import prepare_mining_context

from core.mining.resource_grouping import (
    analyze_resource_grouping,
)

from core.models.capabilities import (
    Capability,
    CapabilityReport,
)

from core.models.mapping import EventLogMapping

from core.models.mining import ResourceGroupingResult


HERE = Path(__file__).resolve().parent

QW = runpy.run_path(
    str(HERE / "test_queue_waiting_time.py")
)

TC = QW["TC"]
DFG = QW["DFG"]
SPANS = QW["SPANS"]

QUEUE = QW["QUEUE"]
START = QW["START"]
COMPLETE = QW["COMPLETE"]

T0 = DFG["T0"]
T1 = DFG["T1"]
T2 = DFG["T2"]


@pytest.fixture(scope="module")
def helpers():

    return runpy.run_path(
        str(HERE / "test_ingestion_acceptance.py")
    )


def ingest(
    helpers,
    rows,
    *,
    role="machine",
    optional_fields=("resource_id",),
    semantics="completion",
    correlation_rule=None,
):

    buffer = io.StringIO(newline="")

    writer = csv.writer(
        buffer,
        lineterminator="\n",
    )

    writer.writerow((
        "case_id",
        "activity",
        "timestamp",
        *optional_fields,
    ))

    writer.writerows(rows)

    source = buffer.getvalue().encode("utf-8")

    lifecycle_mapping = (
        {
            "queue_entry": "queue_entry",
            "start": "start",
            "complete": "complete",
        }
        if semantics == "lifecycle"
        else None
    )

    mapping = helpers["make_mapping"](
        source,
        source_format="csv",
        optional_fields=optional_fields,
        semantics=semantics,
        lifecycle_mapping=lifecycle_mapping,
    )

    payload = mapping.to_contract_dict()

    if role is not None:

        payload["transformations"][
            "resource_role"
        ] = role

    if correlation_rule is not None:

        payload["transformations"][
            "correlation_rule"
        ] = correlation_rule

    mapping = EventLogMapping.model_validate(payload)

    service = helpers["make_service"](mapping)

    result = service.ingest(
        source,
        mapping,
        authorization_ref=helpers["AUTH_REF"],
        quality_report_ref=helpers["QUALITY_REF"],
    )

    assert result.is_successful, (
        result.diagnostics.model_dump_json()
    )

    assert result.mapping_context.resource_role == role

    return result


REFERENCE_ROWS = (
    ("P001", "Cutting", T0, "M01"),
    ("P001", "Welding", T1, "M02"),
    ("P001", "Inspection", T2, ""),
    ("P002", "Cutting", T0, "M01"),
    ("P002", "Welding", T1, "M02"),
    ("P003", "Cutting", T0, "M01"),
    ("P003", "Inspection", T1, ""),
)


def prepare(ingestion):

    mining, quality = TC["prepare"](ingestion)

    return mining


def inventory(result):

    return {
        item.resource_id: item
        for item in result.resources
    }


def lifecycle_ingestion(helpers):

    return ingest(
        helpers,
        [
            (
                "0001", "Welding", QUEUE,
                "W01", "queue_entry", "M01",
            ),
            (
                "0001", "Welding", START,
                "W01", "start", "M01",
            ),
            (
                "0001", "Welding", COMPLETE,
                "W01", "complete", "M01",
            ),
        ],
        optional_fields=(
            "activity_instance_id",
            "lifecycle",
            "resource_id",
        ),
        semantics="lifecycle",
        correlation_rule="case_activity_instance",
    )


def inline_ingestion(helpers):

    return ingest(
        helpers,
        [
            (
                "0001", "Welding", COMPLETE,
                "W01", START, QUEUE, "M01",
            ),
            (
                "0002", "Inspection", COMPLETE,
                "I01", "", "", "",
            ),
        ],
        optional_fields=(
            "activity_instance_id",
            "start_timestamp",
            "queue_entry",
            "resource_id",
        ),
    )


@pytest.fixture
def ingestion(helpers):

    return ingest(
        helpers,
        REFERENCE_ROWS,
    )


@pytest.fixture
def context(ingestion):

    return prepare(ingestion)


# =========================================================
# VERIFIED GROUPING AND RESOURCE ROLES
# =========================================================


@pytest.mark.parametrize(
    "role",
    ["machine", "operator", "station", "pool"],
)
def test_supported_roles_with_complete_coverage(
    helpers, role,
):

    ctx = prepare(
        ingest(
            helpers,
            [
                ("0001", "A", T0, "R01"),
                ("0001", "B", T1, "R02"),
                ("0002", "A", T0, "R01"),
            ],
            role=role,
        )
    )

    result = analyze_resource_grouping(ctx)

    assert result.resource_role == role

    assert result.event_count == 3
    assert result.case_count == 2

    assert result.identified_event_count == 3
    assert result.unidentified_event_count == 0

    assert result.identification_ratio == 1.0

    assert result.resource_count == 2

    assert result.support.eligible_count == 3
    assert result.support.denominator == 3

    assert result.support.distinct_case_count == 2

    assert result.support.coverage_ratio == 1.0

    assert result.support.evidence_status == "available"

    targets = inventory(result)

    assert targets["R01"].observation_count == 2

    assert targets["R01"].distinct_case_count == 2

    assert targets["R02"].observation_count == 1


def test_partial_resource_grouping_and_case_union(
    context,
):

    result = analyze_resource_grouping(context)

    assert result.resource_role == "machine"

    assert result.event_count == 7
    assert result.case_count == 3

    assert result.identified_event_count == 5
    assert result.unidentified_event_count == 2

    assert result.resource_count == 2

    assert result.identification_ratio == pytest.approx(
        5 / 7
    )

    assert result.support.eligible_count == 5

    assert result.support.denominator == 7

    assert result.support.coverage_ratio == pytest.approx(
        5 / 7
    )

    assert result.support.evidence_status == "partial"

    assert result.support.distinct_case_count == 3

    targets = inventory(result)

    assert targets["M01"].observation_count == 3

    assert targets["M01"].distinct_case_count == 3

    assert [
        (item.source_event_index, item.case_id)
        for item in targets["M01"].observations
    ] == [
        (0, "P001"),
        (3, "P002"),
        (5, "P003"),
    ]

    assert targets["M02"].observation_count == 2

    assert targets["M02"].distinct_case_count == 2

    assert [
        (item.source_event_index, item.case_id)
        for item in targets["M02"].observations
    ] == [
        (1, "P001"),
        (4, "P002"),
    ]

    assert sum(
        item.distinct_case_count
        for item in result.resources
    ) == 5

    assert result.support.distinct_case_count == 3


def test_no_identified_resources(helpers):

    ctx = prepare(
        ingest(
            helpers,
            [
                ("0001", "A", T0, ""),
                ("0002", "B", T1, ""),
            ],
        )
    )

    result = analyze_resource_grouping(ctx)

    assert result.identified_event_count == 0

    assert result.unidentified_event_count == 2

    assert result.identification_ratio == 0.0

    assert result.resource_count == 0

    assert result.resources == ()

    assert result.support.eligible_count == 0

    assert result.support.denominator == 2

    assert result.support.distinct_case_count == 0

    assert result.support.coverage_ratio == 0.0

    assert result.support.evidence_status == "unavailable"


@pytest.mark.parametrize(
    "role",
    [None, "department", "Machine"],
)
def test_identification_preserved_when_grouping_unavailable(
    helpers, role,
):

    ctx = prepare(
        ingest(
            helpers,
            REFERENCE_ROWS,
            role=role,
        )
    )

    result = analyze_resource_grouping(ctx)

    assert result.resource_role == role

    assert result.identified_event_count == 5

    assert result.unidentified_event_count == 2

    assert result.identification_ratio == pytest.approx(
        5 / 7
    )

    assert result.resources == ()

    assert result.resource_count == 0

    assert result.support.eligible_count == 0

    assert result.support.denominator == 7

    assert result.support.distinct_case_count == 0

    assert result.support.coverage_ratio == 0.0

    assert result.support.evidence_status == "unavailable"

    assert result.support.limitations


# =========================================================
# IDENTITY AND OBSERVATION CONSERVATION
# =========================================================


def test_resource_identifiers_are_preserved_exactly(
    helpers,
):

    ctx = prepare(
        ingest(
            helpers,
            [
                ("0007", "A", T2, "0007"),
                ("7", "A", T0, "7"),
                ("0007", "B", T0, "0007"),
                ("0007", "C", T1, "Macchina \u03b1"),
            ],
        )
    )

    result = analyze_resource_grouping(ctx)

    targets = inventory(result)

    assert set(targets) == {
        "0007",
        "7",
        "Macchina \u03b1",
    }

    assert [
        item.source_event_index
        for item in targets["0007"].observations
    ] == [0, 2]

    assert tuple(
        item.resource_id
        for item in result.resources
    ) == ("0007", "7", "Macchina \u03b1")


def test_potential_duplicates_are_not_removed(helpers):

    ctx = prepare(
        ingest(
            helpers,
            [
                ("0001", "A", T0, "M01"),
                ("0001", "A", T0, "M01"),
                ("0001", "B", T1, "M01"),
            ],
        )
    )

    result = analyze_resource_grouping(ctx)

    target, = result.resources

    assert result.event_count == 3

    assert target.observation_count == 3

    assert [
        item.source_event_index
        for item in target.observations
    ] == [0, 1, 2]

    assert target.distinct_case_count == 1

    assert result.support.eligible_count == 3


def test_lifecycle_observations_are_not_occurrence_counts(
    helpers,
):

    ingestion = lifecycle_ingestion(helpers)

    ctx = prepare(ingestion)

    result = analyze_resource_grouping(ctx)

    target, = result.resources

    assert result.event_count == 3

    assert result.case_count == 1

    assert target.observation_count == 3

    assert result.support.eligible_count == 3

    assert target.distinct_case_count == 1

    _, quality = TC["prepare"](ingestion)

    assert len(
        quality.temporal_assessment.occurrences
    ) == 1


# =========================================================
# ASSESSMENT AND PROVENANCE
# =========================================================


def test_resource_assessment_and_json_round_trip(context):

    assessment = context.assessment_for(
        Capability.RESOURCE_GROUPING
    )

    before_log = context.log.model_dump_json()

    before_report = (
        context.capability_report.model_dump_json()
    )

    first = analyze_resource_grouping(context)

    second = analyze_resource_grouping(context)

    assert first == second

    assert first.support.coverage == assessment.coverage

    assert first.support.evidence_status == (
        assessment.evidence_status
    )

    assert first.support.limitations == (
        assessment.limitations
    )

    provenance = first.provenance

    assert provenance.view == "canonical_event"

    assert provenance.algorithm_id == "resource-grouping"

    assert provenance.algorithm_version == "0.1.0"

    assert provenance.canonical_log_sha256 == (
        context.mapping_context.canonical_log_sha256
    )

    assert provenance.mapping_revision_fingerprint == (
        context.mapping_context.revision_fingerprint
    )

    assert provenance.capability_report_ref == (
        context.capability_report.capability_report_ref
    )

    assert provenance.quality_provenance == (
        context.capability_report.provenance
    )

    serialized = first.model_dump_json()

    restored = ResourceGroupingResult.model_validate_json(
        serialized
    )

    assert restored == first

    assert restored.model_dump_json() == serialized

    assert second.model_dump_json() == serialized

    assert context.log.model_dump_json() == before_log

    assert (
        context.capability_report.model_dump_json()
        == before_report
    )

    assert assessment.implementation_status == (
        "not_implemented"
    )

    with pytest.raises(ValidationError):

        restored.resource_role = "different"


# =========================================================
# INVALID INPUTS AND ASSESSMENTS
# =========================================================


def test_resource_grouping_requires_context():

    with pytest.raises(
        TypeError,
        match="Expected a prepared MiningContext",
    ):

        analyze_resource_grouping(None)


def modified_context(ingestion, context, **changes):

    payload = context.capability_report.model_dump(
        mode="python"
    )

    for assessment in payload["assessments"]:

        if assessment["capability"] == (
            Capability.RESOURCE_GROUPING
        ):

            assessment.update(changes)

    report = CapabilityReport.model_validate(
        payload
    )

    return prepare_mining_context(
        ingestion,
        report,
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"coverage": None},
            "requires explicit evidence coverage",
        ),
        (
            {
                "coverage": {
                    "unit": "case",
                    "eligible_count": 5,
                    "denominator": 7,
                },
            },
            "requires event-level evidence",
        ),
        (
            {
                "coverage": {
                    "unit": "event",
                    "eligible_count": 5,
                    "denominator": 8,
                },
            },
            "differs from canonical population",
        ),
        (
            {
                "coverage": {
                    "unit": "event",
                    "eligible_count": 4,
                    "denominator": 7,
                },
            },
            "differs from declared-role policy",
        ),
        (
            {
                "coverage": {
                    "unit": "event",
                    "eligible_count": 0,
                    "denominator": 7,
                },
                "evidence_status": "unavailable",
            },
            "differs from declared-role policy",
        ),
    ],
)
def test_inconsistent_resource_coverage_rejected(
    ingestion, context, changes, message,
):

    ctx = modified_context(
        ingestion,
        context,
        **changes,
    )

    with pytest.raises(
        ValueError,
        match=message,
    ):

        analyze_resource_grouping(ctx)


@pytest.mark.parametrize(
    "role",
    [None, "department"],
)
def test_unsupported_role_cannot_be_made_eligible(
    helpers, role,
):

    ingestion = ingest(
        helpers,
        [
            ("0001", "A", T0, "R01"),
            ("0002", "B", T1, "R02"),
        ],
        role=role,
    )

    context = prepare(ingestion)

    changed = modified_context(
        ingestion,
        context,
        coverage={
            "unit": "event",
            "eligible_count": 2,
            "denominator": 2,
        },
        evidence_status="available",
        limitations=(),
    )

    with pytest.raises(
        ValueError,
        match="differs from declared-role policy",
    ):

        analyze_resource_grouping(changed)


def test_inconsistent_qualitative_status_rejected(
    helpers,
):

    ingestion = ingest(
        helpers,
        [
            ("0001", "A", T0, "M01"),
            ("0002", "B", T1, "M02"),
        ],
    )

    context = prepare(ingestion)

    changed = modified_context(
        ingestion,
        context,
        evidence_status="partial",
        limitations=("Artificial qualitative limitation.",),
    )

    with pytest.raises(
        ValueError,
        match="status differs from assessment policy",
    ):

        analyze_resource_grouping(changed)


# =========================================================
# LIBRARY INDEPENDENCE
# =========================================================


def test_resource_grouping_does_not_invoke_pm4py(
    monkeypatch, context,
):

    def unexpected_call(*args, **kwargs):

        pytest.fail(
            "Resource grouping unexpectedly invoked PM4Py"
        )

    for name in (
        "discover_dfg",
        "get_variants",
        "discover_performance_dfg",
    ):

        monkeypatch.setattr(
            pm4py_adapter.pm4py,
            name,
            unexpected_call,
        )

    result = analyze_resource_grouping(context)

    assert result.support.eligible_count == 5


# =========================================================
# EIGHT-ALGORITHM INTEGRATION
# =========================================================


from core.mining.temporal_context import (
    prepare_temporal_mining_context,
)

from core.mining.processing_duration import (
    analyze_processing_duration,
)

from core.mining.queue_waiting_time import (
    analyze_queue_waiting_time,
)

from core.models.mining_outcomes import AnalysisOutcome

from core.models.mining_result import MiningResult


EVENT_ALGORITHMS = {
    **SPANS["STRUCTURAL_AND_TEMPORAL_ALGORITHMS"],

    Capability.RESOURCE_GROUPING:
        analyze_resource_grouping,
}


OCCURRENCE_ALGORITHMS = {
    Capability.PROCESSING_DURATION:
        analyze_processing_duration,

    Capability.QUEUE_WAITING_TIME:
        analyze_queue_waiting_time,
}


def integrated_resource_result(ingestion):
    """Test-only orchestration of all eight mining algorithms."""

    mining, quality = TC["prepare"](ingestion)

    original = quality.capability_report

    implemented = {
        *EVENT_ALGORITHMS,
        *OCCURRENCE_ALGORITHMS,
    }

    payload = original.model_dump(mode="python")

    payload["capability_report_ref"] = (
        "synthetic-eight-algorithm-execution-report"
    )

    for item in payload["assessments"]:

        if item["capability"] in implemented:

            item["implementation_status"] = (
                "implemented"
            )

    execution = CapabilityReport.model_validate(
        payload
    )

    execution_context = prepare_mining_context(
        ingestion,
        execution,
    )

    temporal_context = prepare_temporal_mining_context(
        execution_context,
        quality,
    )

    outcomes = []

    for capability in Capability:

        assessment = execution_context.assessment_for(
            capability
        )

        if capability in EVENT_ALGORITHMS:

            result = EVENT_ALGORITHMS[capability](
                execution_context
            )

        elif capability in OCCURRENCE_ALGORITHMS:

            result = OCCURRENCE_ALGORITHMS[capability](
                temporal_context
            )

        else:

            outcomes.append(
                AnalysisOutcome(
                    assessment=assessment,
                    status="skipped_not_implemented",
                )
            )

            continue

        outcomes.append(
            AnalysisOutcome(
                assessment=assessment,
                status="completed",
                result=result,
            )
        )

    return MiningResult(
        original_capability_report=original,
        execution_capability_report=execution,
        canonical_log_sha256=(
            mining.mapping_context.canonical_log_sha256
        ),
        mapping_revision_fingerprint=(
            mining.mapping_context.revision_fingerprint
        ),
        event_count=len(mining.log.events),
        case_count=len({
            event.case_id
            for event in mining.log.events
        }),
        outcomes=tuple(outcomes),
    )


@pytest.mark.parametrize(
    (
        "profile",
        "identified",
        "eligible",
        "processing_count",
        "waiting_count",
    ),
    [
        ("completion_only", 0, 0, 0, 0),
        ("partial_resources", 5, 5, 0, 0),
        ("missing_role", 5, 0, 0, 0),
        ("unsupported_role", 5, 0, 0, 0),
        ("inline", 1, 1, 1, 1),
        ("lifecycle", 3, 3, 1, 1),
    ],
)
def test_real_eight_algorithm_integration(
    helpers,
    profile,
    identified,
    eligible,
    processing_count,
    waiting_count,
):

    if profile == "completion_only":

        ingestion = DFG["ingest_rows"](
            helpers,
            DFG["REFERENCE_ROWS"],
        )

    elif profile == "inline":

        ingestion = inline_ingestion(helpers)

    elif profile == "lifecycle":

        ingestion = lifecycle_ingestion(helpers)

    else:

        role = {
            "partial_resources": "machine",
            "missing_role": None,
            "unsupported_role": "department",
        }[profile]

        ingestion = ingest(
            helpers,
            REFERENCE_ROWS,
            role=role,
        )

    result = integrated_resource_result(
        ingestion
    )

    assert not result.has_failures

    assert len(result.outcomes) == 12

    assert sum(
        item.is_completed
        for item in result.outcomes
    ) == 8

    assert sum(
        item.status == "skipped_not_implemented"
        for item in result.outcomes
    ) == 4

    grouping = result.outcome_for(
        Capability.RESOURCE_GROUPING
    ).result

    processing = result.outcome_for(
        Capability.PROCESSING_DURATION
    ).result

    waiting = result.outcome_for(
        Capability.QUEUE_WAITING_TIME
    ).result

    assert grouping.identified_event_count == identified

    assert grouping.support.eligible_count == eligible

    assert grouping.support.denominator == (
        result.event_count
    )

    assert processing.support.eligible_count == (
        processing_count
    )

    assert waiting.support.eligible_count == (
        waiting_count
    )

    canonical = {
        event.source_event_index: event
        for event in ingestion.canonical_log.events
    }

    observed_indices = set()

    for resource in grouping.resources:

        for observation in resource.observations:

            index = observation.source_event_index

            assert index not in observed_indices

            observed_indices.add(index)

            event = canonical[index]

            assert resource.resource_id == event.resource_id

            assert observation.case_id == event.case_id

    expected_indices = (
        {
            index
            for index, event in canonical.items()
            if event.resource_id is not None
        }
        if eligible
        else set()
    )

    assert observed_indices == expected_indices

    assert len(observed_indices) == eligible

    if profile == "lifecycle":

        assert grouping.support.eligible_count == 3

        assert processing.candidate_occurrence_count == 1

        assert waiting.candidate_occurrence_count == 1

        assert processing.activities[0].statistics.mean_seconds == (
            600
        )

        assert waiting.activities[0].statistics.mean_seconds == (
            300
        )

    if not eligible:

        assert grouping.resources == ()

        assert grouping.support.evidence_status == (
            "unavailable"
        )

    for assessment in (
        result.original_capability_report.assessments
    ):

        assert assessment.implementation_status == (
            "not_implemented"
        )

    serialized = result.model_dump_json()

    restored = MiningResult.model_validate_json(
        serialized
    )

    assert restored == result

    assert restored.model_dump_json() == serialized
