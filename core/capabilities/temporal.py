"""Deterministic assessment of processing and waiting evidence.

The component evaluates admissibility without calculating
durations or executing process mining algorithms.
"""

from collections import Counter
from dataclasses import dataclass

from core.capabilities.endpoint_resolution import (
    resolve_occurrence_evidence,
)

from core.models.capabilities import (
    Capability,
    CapabilityAssessment,
    EvidenceCoverage,
    EvidenceStatus,
    EvidenceUnit,
    ImplementationStatus,
)

from core.models.mapping_context import VerifiedMappingContext

from core.models.occurrence import (
    EndpointField,
    IntervalEvidenceStatus,
    OccurrenceEvidence,
)

from core.services.ingestion_service import IngestionResult


@dataclass(frozen=True, slots=True)
class RedundantEndpointLimitation:
    """Reference to invalid redundant temporal evidence.

    The original diagnostic remains in the Quality Report.
    The occurrence anchor identifies the affected group.
    Only independently admissible capabilities are listed.
    """

    source_event_index: int

    field: EndpointField

    diagnostic_code: str

    occurrence_anchor: int

    capabilities: tuple[Capability, ...]


@dataclass(frozen=True, slots=True)
class TemporalAssessmentResult:
    """Internal result preserving aggregate and detailed evidence."""

    mapping_context: VerifiedMappingContext

    occurrences: tuple[OccurrenceEvidence, ...]

    assessments: tuple[CapabilityAssessment, ...]

    redundant_endpoint_limitations: tuple[
        RedundantEndpointLimitation, ...
    ] = ()

    @property
    def eligible_processing_occurrences(
        self,
    ) -> tuple[OccurrenceEvidence, ...]:

        return tuple(
            occurrence
            for occurrence in self.occurrences
            if occurrence.processing_status
            == IntervalEvidenceStatus.ELIGIBLE
        )

    @property
    def eligible_waiting_occurrences(
        self,
    ) -> tuple[OccurrenceEvidence, ...]:

        return tuple(
            occurrence
            for occurrence in self.occurrences
            if occurrence.waiting_status
            == IntervalEvidenceStatus.ELIGIBLE
        )


def find_redundant_endpoint_limitations(
    ingestion: IngestionResult,
    occurrences: tuple[OccurrenceEvidence, ...],
) -> tuple[RedundantEndpointLimitation, ...]:
    """Associate invalid optional timestamps with eligible intervals.

    The current event normalizer emits warnings at exact
    record/field locations for invalid optional values.

    Missing attributes and declared missing values are not
    treated as invalid redundant evidence.

    No endpoint is reconstructed from diagnostic messages.
    """

    log = ingestion.canonical_log

    assert log is not None

    events_by_index = {
        event.source_event_index: event
        for event in log.events
    }

    occurrences_by_index = {
        index: occurrence
        for occurrence in occurrences
        for index in occurrence.source_event_indices
    }

    limitations: set[RedundantEndpointLimitation] = set()

    for issue in ingestion.diagnostics.warnings:

        if issue.code in (
            "SOURCE_ATTRIBUTE_MISSING",
            "SOURCE_VALUE_MISSING",
        ):

            continue

        location = issue.location

        if (
            len(location) != 3
            or location[0] != "records"
            or type(location[1]) is not int
            or location[2] not in (
                "start_timestamp",
                "queue_entry",
            )
        ):

            continue

        index = location[1]

        field = EndpointField(location[2])

        event = events_by_index.get(index)

        occurrence = occurrences_by_index.get(index)

        if (
            event is None
            or occurrence is None
            or getattr(event, field.value) is not None
        ):

            continue

        affected: list[Capability] = []

        if (
            field == EndpointField.START_TIMESTAMP
            and occurrence.processing_status
            == IntervalEvidenceStatus.ELIGIBLE
        ):

            affected.append(
                Capability.PROCESSING_DURATION
            )

        if (
            occurrence.waiting_status
            == IntervalEvidenceStatus.ELIGIBLE
        ):

            affected.append(
                Capability.QUEUE_WAITING_TIME
            )

        if not affected:

            continue

        limitations.add(
            RedundantEndpointLimitation(
                source_event_index=index,
                field=field,
                diagnostic_code=issue.code,
                occurrence_anchor=(
                    occurrence.source_event_indices[0]
                ),
                capabilities=tuple(affected),
            )
        )

    return tuple(
        sorted(
            limitations,
            key=lambda item: (
                item.source_event_index,
                item.field.value,
                item.diagnostic_code,
            ),
        )
    )


def _population_denominator(
    occurrences: tuple[OccurrenceEvidence, ...],
) -> int | None:
    """Return a known population size only when justified.

    Candidate groups are not automatically distinct
    productive occurrences.

    Uncertain associations conservatively prevent a known
    denominator for the complete observed population.
    """

    if any(
        occurrence.association_ambiguities
        for occurrence in occurrences
    ):

        return None

    return len(occurrences)


def _assess_interval_capability(
    *,
    capability: Capability,
    occurrences: tuple[OccurrenceEvidence, ...],
    denominator: int | None,
    redundant_endpoint_limitations: tuple[
        RedundantEndpointLimitation, ...
    ],
) -> CapabilityAssessment:

    if capability == Capability.PROCESSING_DURATION:

        status_attribute = "processing_status"

        other_attribute = "waiting_status"

        scope = (
            "Observed elapsed start-to-completion intervals "
            "within admissible activity occurrences."
        )

        interpretation = (
            "Elapsed processing duration does not establish "
            "continuous active machine or operator time."
        )

    else:

        status_attribute = "waiting_status"

        other_attribute = "processing_status"

        scope = (
            "Observed elapsed queue-entry-to-service-start "
            "intervals within admissible activity occurrences."
        )

        interpretation = (
            "Observed waiting intervals do not establish "
            "queue occupancy, resource utilization or capacity."
        )

    status_counts = Counter(
        getattr(occurrence, status_attribute)
        for occurrence in occurrences
    )

    eligible_count = status_counts[
        IntervalEvidenceStatus.ELIGIBLE
    ]

    limitations: list[str] = []

    if denominator is None:

        limitations.append(
            "The complete observed occurrence population "
            "cannot be reliably established because "
            "association ambiguities remain."
        )

    for interval_status in (
        IntervalEvidenceStatus.MISSING,
        IntervalEvidenceStatus.AMBIGUOUS,
        IntervalEvidenceStatus.CONTRADICTORY,
    ):

        count = status_counts[interval_status]

        if count:

            limitations.append(
                f"{count} candidate occurrence groups have "
                f"{interval_status.value} interval evidence."
            )

    affected_occurrence_count = len({
        item.occurrence_anchor
        for item in redundant_endpoint_limitations
        if capability in item.capabilities
    })

    if affected_occurrence_count:

        limitations.append(
            f"{affected_occurrence_count} admissible intervals "
            "have invalid redundant endpoint evidence. "
            "Independently valid resolved endpoints are retained; "
            "the invalid source values are not used."
        )

    if eligible_count == 0:

        status = EvidenceStatus.UNAVAILABLE

        limitations.append(
            "No admissible interval evidence is available "
            "within the declared scope."
        )

    elif (
        denominator is None
        or eligible_count < denominator
        or affected_occurrence_count > 0
    ):

        status = EvidenceStatus.PARTIAL

    else:

        status = EvidenceStatus.AVAILABLE

    # A problem affecting the other interval does not
    # automatically invalidate an independently valid pair.

    other_interval_conflicts = sum(
        getattr(occurrence, status_attribute)
        == IntervalEvidenceStatus.ELIGIBLE
        and getattr(occurrence, other_attribute) in (
            IntervalEvidenceStatus.AMBIGUOUS,
            IntervalEvidenceStatus.CONTRADICTORY,
        )
        for occurrence in occurrences
    )

    if other_interval_conflicts:

        limitations.append(
            f"{other_interval_conflicts} admissible intervals "
            "belong to occurrences with ambiguous or "
            "contradictory evidence for the other interval. "
            "Eligibility applies only to the assessed "
            "endpoint pair."
        )

    rationale = (
        f"{eligible_count} admissible intervals were identified "
        f"among {len(occurrences)} candidate occurrence groups. "
        f"{interpretation}"
    )

    return CapabilityAssessment(
        capability=capability,
        evidence_status=status,
        implementation_status=(
            ImplementationStatus.NOT_IMPLEMENTED
        ),
        scope=scope,
        rationale=rationale,
        limitations=tuple(limitations),
        coverage=EvidenceCoverage(
            unit=EvidenceUnit.OCCURRENCE,
            eligible_count=eligible_count,
            denominator=denominator,
        ),
    )


def assess_temporal_capabilities(
    ingestion: IngestionResult,
) -> TemporalAssessmentResult:
    """Assess processing and waiting evidence independently.

    Occurrence resolution validates the ingestion outcome
    and the binding to the verified mapping context.

    The same resolved evidence is retained for subsequent
    deterministic metric calculations.
    """

    occurrences = resolve_occurrence_evidence(
        ingestion
    )

    context = ingestion.mapping_context

    assert context is not None

    denominator = _population_denominator(
        occurrences
    )

    redundant_endpoint_limitations = (
        find_redundant_endpoint_limitations(
            ingestion,
            occurrences,
        )
    )

    assessments = tuple(
        _assess_interval_capability(
            capability=capability,
            occurrences=occurrences,
            denominator=denominator,
            redundant_endpoint_limitations=(
                redundant_endpoint_limitations
            ),
        )
        for capability in (
            Capability.PROCESSING_DURATION,
            Capability.QUEUE_WAITING_TIME,
        )
    )

    return TemporalAssessmentResult(
        mapping_context=context,
        occurrences=occurrences,
        assessments=assessments,
        redundant_endpoint_limitations=(
            redundant_endpoint_limitations
        ),
    )
