"""Canonical event-level resource grouping.

Resource identification completeness is distinct from
semantic grouping eligibility.

Observed resource frequencies do not establish occurrence
assignments, active workload, utilization or capacity.
"""

from collections import defaultdict
from typing import Final

from core.capabilities.resource import SUPPORTED_RESOURCE_ROLES

from core.mining.context import MiningContext

from core.models.capabilities import (
    Capability,
    EvidenceStatus,
    EvidenceUnit,
)

from core.models.mining import (
    AnalysisView,
    ResourceFrequency,
    ResourceGroupingResult,
    ResourceObservation,
)


ALGORITHM_ID: Final[str] = "resource-grouping"
ALGORITHM_VERSION: Final[str] = "0.1.0"


def analyze_resource_grouping(
    context: MiningContext,
) -> ResourceGroupingResult:
    """Group eligible canonical observations by resource ID.

    All identified observations are retained when the declared
    resource role is supported.

    When the role is missing or unsupported, identification
    completeness is preserved but grouping explicitly abstains.

    The inherited assessment must agree with the canonical
    population and the current resource-role policy.
    """

    if not isinstance(context, MiningContext):

        raise TypeError(
            "Expected a prepared MiningContext"
        )

    events = context.log.events

    event_count = len(events)

    case_count = len({
        event.case_id
        for event in events
    })

    role = context.mapping_context.resource_role

    identified = tuple(
        event
        for event in events
        if event.resource_id is not None
    )

    eligible = (
        identified
        if role in SUPPORTED_RESOURCE_ROLES
        else ()
    )

    eligible_count = len(eligible)

    assessment = context.assessment_for(
        Capability.RESOURCE_GROUPING
    )

    coverage = assessment.coverage

    if coverage is None:

        raise ValueError(
            "Resource grouping requires explicit evidence coverage"
        )

    if coverage.unit != EvidenceUnit.EVENT:

        raise ValueError(
            "Resource grouping requires event-level evidence"
        )

    if coverage.denominator != event_count:

        raise ValueError(
            "Resource coverage differs from canonical population"
        )

    if coverage.eligible_count != eligible_count:

        raise ValueError(
            "Resource eligibility differs from declared-role policy"
        )

    if eligible_count == 0:

        expected_status = EvidenceStatus.UNAVAILABLE

    elif eligible_count < event_count:

        expected_status = EvidenceStatus.PARTIAL

    else:

        expected_status = EvidenceStatus.AVAILABLE

    if assessment.evidence_status != expected_status:

        raise ValueError(
            "Resource evidence status differs from assessment policy"
        )

    groups: dict[
        str,
        list[ResourceObservation],
    ] = defaultdict(list)

    for event in eligible:

        groups[event.resource_id].append(
            ResourceObservation(
                case_id=event.case_id,
                source_event_index=event.source_event_index,
            )
        )

    resources = tuple(
        ResourceFrequency(
            resource_id=resource_id,
            observations=tuple(sorted(
                observations,
                key=lambda item: item.source_event_index,
            )),
        )
        for resource_id, observations
        in sorted(groups.items())
    )

    support = context.support_for(
        Capability.RESOURCE_GROUPING,
        distinct_case_count=len({
            event.case_id
            for event in eligible
        }),
    )

    provenance = context.provenance_for(
        view=AnalysisView.CANONICAL_EVENT,
        algorithm_id=ALGORITHM_ID,
        algorithm_version=ALGORITHM_VERSION,
    )

    return ResourceGroupingResult(
        provenance=provenance,
        support=support,
        resource_role=role,
        event_count=event_count,
        case_count=case_count,
        identified_event_count=len(identified),
        resources=resources,
    )
