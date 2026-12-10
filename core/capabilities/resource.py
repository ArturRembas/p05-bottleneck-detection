"""Conservative assessment of resource and advanced capabilities.

Observed resource labels do not establish capacity, utilization,
queue occupancy or persistent operational bottlenecks.
"""

from core.models.capabilities import (
    Capability,
    CapabilityAssessment,
    EvidenceCoverage,
    EvidenceStatus,
    EvidenceUnit,
    ImplementationStatus,
)

from core.models.event_log import CanonicalEventLog

from core.services.ingestion_service import IngestionResult


SUPPORTED_RESOURCE_ROLES = frozenset({
    "machine",
    "operator",
    "station",
    "pool",
})


def _assess_resource_grouping(
    log: CanonicalEventLog,
    resource_role: str | None,
) -> CapabilityAssessment:
    """Assess grouping of observed resource labels only."""

    denominator = len(log.events)

    identified_count = sum(
        event.resource_id is not None
        for event in log.events
    )

    limitations: list[str] = []

    if resource_role is None:

        eligible_count = 0

        limitations.append(
            "The verified mapping does not declare "
            "the meaning of resource identifiers."
        )

    elif resource_role not in SUPPORTED_RESOURCE_ROLES:

        eligible_count = 0

        limitations.append(
            "The declared resource role is not supported "
            "by the current assessment policy."
        )

    else:

        eligible_count = identified_count

    missing_count = denominator - identified_count

    if missing_count:

        limitations.append(
            f"{missing_count} canonical observations "
            "have no resource identifier."
        )

    if eligible_count == 0:

        status = EvidenceStatus.UNAVAILABLE

        limitations.append(
            "No admissible resource grouping evidence "
            "is available."
        )

    elif eligible_count < denominator:

        status = EvidenceStatus.PARTIAL

    else:

        status = EvidenceStatus.AVAILABLE

    return CapabilityAssessment(
        capability=Capability.RESOURCE_GROUPING,
        evidence_status=status,
        implementation_status=(
            ImplementationStatus.NOT_IMPLEMENTED
        ),
        scope=(
            "Observed resource identifiers in the "
            "canonical event-level view."
        ),
        rationale=(
            f"{identified_count} of {denominator} canonical "
            "observations contain a resource identifier. "
            f"{eligible_count} observations are admissible "
            "under the current resource-role policy. "
            "Grouping does not establish occurrence-level "
            "resource assignments or resource capacity."
        ),
        limitations=tuple(limitations),
        coverage=EvidenceCoverage(
            unit=EvidenceUnit.EVENT,
            eligible_count=eligible_count,
            denominator=denominator,
        ),
    )


def _unsupported_advanced_capability(
    *,
    capability: Capability,
    scope: str,
    rationale: str,
    limitations: tuple[str, ...],
) -> CapabilityAssessment:
    """Represent an unsupported analysis without fake coverage."""

    return CapabilityAssessment(
        capability=capability,
        evidence_status=EvidenceStatus.UNAVAILABLE,
        implementation_status=(
            ImplementationStatus.NOT_IMPLEMENTED
        ),
        scope=scope,
        rationale=rationale,
        limitations=limitations,
        coverage=None,
    )


def assess_resource_and_advanced_capabilities(
    ingestion: IngestionResult,
) -> tuple[CapabilityAssessment, ...]:
    """Assess resource grouping and unsupported advanced metrics.

    The current canonical contract does not establish complete
    operational observation windows, queue state or capacity.

    Unsupported measures are not represented as numeric zero.
    """

    if not isinstance(ingestion, IngestionResult):

        raise TypeError(
            "Resource assessment requires an IngestionResult"
        )

    log = ingestion.canonical_log

    if not ingestion.is_successful or log is None:

        raise ValueError(
            "Resource assessment requires successful ingestion"
        )

    context = ingestion.mapping_context

    if context is None:

        raise ValueError(
            "Resource assessment requires a verified "
            "mapping context"
        )

    context.assert_matches_log(log)

    return (
        _assess_resource_grouping(
            log,
            context.resource_role,
        ),
        _unsupported_advanced_capability(
            capability=Capability.WAITING_TIME_DYNAMICS,
            scope=(
                "Temporal evolution of observed waiting "
                "within a declared observation window."
            ),
            rationale=(
                "The current input contract does not establish "
                "a verified observation window."
            ),
            limitations=(
                "The observation window is not established.",
                "Minimum and maximum recorded timestamps "
                "do not establish complete observation coverage.",
                "Waiting observations alone do not establish "
                "persistent capacity limitations.",
            ),
        ),
        _unsupported_advanced_capability(
            capability=Capability.QUEUE_LENGTH,
            scope=(
                "Queue occupancy and backlog over time."
            ),
            rationale=(
                "The canonical log does not establish complete "
                "queue occupancy evidence."
            ),
            limitations=(
                "Queue arrival and removal coverage is unknown.",
                "Initial and boundary queue conditions "
                "are not established.",
                "Completed waiting intervals alone cannot "
                "establish general queue occupancy.",
            ),
        ),
        _unsupported_advanced_capability(
            capability=Capability.RESOURCE_UTILIZATION,
            scope=(
                "Resource busy time relative to available "
                "resource capacity and time."
            ),
            rationale=(
                "Observed resource identifiers and elapsed "
                "intervals do not establish utilization."
            ),
            limitations=(
                "Reliable active busy intervals are not established.",
                "Available resource capacity and calendars "
                "are not established.",
                "Concurrent resource usage and interval overlap "
                "require additional evidence.",
            ),
        ),
        _unsupported_advanced_capability(
            capability=Capability.CAPACITY_BOTTLENECK_ASSESSMENT,
            scope=(
                "Assessment of persistent capacity-related "
                "process constraints."
            ),
            rationale=(
                "Observed delays alone do not establish "
                "a capacity bottleneck."
            ),
            limitations=(
                "Resource capacity is not established.",
                "Demand and workload evidence is insufficient.",
                "Persistence of the operational constraint "
                "is not established.",
                "Long durations and positive waiting times "
                "are not sufficient proof of capacity bottlenecks.",
            ),
        ),
    )
