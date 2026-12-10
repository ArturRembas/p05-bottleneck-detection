"""Prepared occurrence-level context for temporal mining.

Occurrence association, endpoint resolution and interval
eligibility are inherited from WP-M2-04.

This module verifies internal consistency without repeating
the temporal assessment or authenticating caller-built objects.
"""

from dataclasses import dataclass

from core.capabilities.temporal import (
    TemporalAssessmentResult,
    find_redundant_endpoint_limitations,
)

from core.mining.context import MiningContext

from core.models.capabilities import (
    Capability,
    EvidenceUnit,
    ImplementationStatus,
)

from core.models.occurrence import (
    IntervalEvidenceStatus,
    OccurrenceEvidence,
)

from core.services.quality_service import QualityCapabilityResult


TEMPORAL_CAPABILITIES = frozenset({
    Capability.PROCESSING_DURATION,
    Capability.QUEUE_WAITING_TIME,
})


@dataclass(frozen=True, slots=True)
class TemporalMiningContext:
    """Prepared occurrence-level analytical inputs.

    This context must originate from the trusted internal
    ingestion and assessment workflow.
    """

    mining_context: MiningContext

    temporal_assessment: TemporalAssessmentResult

    @property
    def occurrences(self) -> tuple[OccurrenceEvidence, ...]:

        return self.temporal_assessment.occurrences

    @property
    def eligible_processing_occurrences(
        self,
    ) -> tuple[OccurrenceEvidence, ...]:

        return (
            self.temporal_assessment
            .eligible_processing_occurrences
        )

    @property
    def eligible_waiting_occurrences(
        self,
    ) -> tuple[OccurrenceEvidence, ...]:

        return (
            self.temporal_assessment
            .eligible_waiting_occurrences
        )

    @property
    def candidate_occurrence_count(self) -> int:

        return len(self.occurrences)

    @property
    def occurrence_denominator(self) -> int | None:

        if any(
            occurrence.association_ambiguities
            for occurrence in self.occurrences
        ):
            return None

        return self.candidate_occurrence_count


def _validate_report_projection(
    context: MiningContext,
    quality: QualityCapabilityResult,
) -> None:

    original = quality.capability_report

    execution = context.capability_report

    if (
        quality.quality_report.provenance
        != original.provenance
        or original.provenance
        != execution.provenance
    ):

        raise ValueError(
            "Temporal assessment provenance differs"
        )

    original_assessments = {
        item.capability: item
        for item in original.assessments
    }

    execution_assessments = {
        item.capability: item
        for item in execution.assessments
    }

    for capability in Capability:

        before = original_assessments[capability]

        after = execution_assessments[capability]

        if (
            before.model_dump(
                exclude={"implementation_status"}
            )
            != after.model_dump(
                exclude={"implementation_status"}
            )
        ):

            raise ValueError(
                "Temporal context assessment projection "
                "changed evidence information"
            )

        if (
            before.implementation_status
            == ImplementationStatus.IMPLEMENTED
            and after.implementation_status
            != ImplementationStatus.IMPLEMENTED
        ):

            raise ValueError(
                "Temporal context cannot downgrade implementation"
            )

    assessments = quality.temporal_assessment.assessments

    if (
        len(assessments) != len(TEMPORAL_CAPABILITIES)
        or {
            item.capability
            for item in assessments
        } != TEMPORAL_CAPABILITIES
    ):

        raise ValueError(
            "Invalid temporal assessment inventory"
        )

    for assessment in assessments:

        if (
            assessment
            != original_assessments[assessment.capability]
        ):

            raise ValueError(
                "Temporal assessment differs from original report"
            )


def _validate_occurrence_references(
    context: TemporalMiningContext,
) -> None:

    events = {
        event.source_event_index: event
        for event in context.mining_context.log.events
    }

    owners = {}

    for occurrence in context.occurrences:

        for index in occurrence.source_event_indices:

            if index not in events:

                raise ValueError(
                    "Occurrence references an unknown observation"
                )

            if index in owners:

                raise ValueError(
                    "Observation belongs to multiple occurrences"
                )

            event = events[index]

            if (
                event.case_id != occurrence.case_id
                or event.activity != occurrence.activity
            ):

                raise ValueError(
                    "Occurrence identity differs from canonical observation"
                )

            owners[index] = occurrence

        for endpoint in (
            occurrence.queue_entry,
            occurrence.start,
            occurrence.completion,
        ):

            for observation in endpoint.observations:

                event = events.get(
                    observation.source_event_index
                )

                if (
                    event is None
                    or observation.source_event_index
                    not in occurrence.source_event_indices
                    or getattr(
                        event,
                        observation.field.value,
                    ) != observation.timestamp
                ):

                    raise ValueError(
                        "Endpoint evidence differs from canonical observation"
                    )

    if set(owners) != set(events):

        raise ValueError(
            "Occurrence inventory does not partition canonical observations"
        )

    for limitation in (
        context.temporal_assessment
        .redundant_endpoint_limitations
    ):

        index = limitation.source_event_index

        occurrence = owners.get(index)

        if (
            occurrence is None
            or limitation.occurrence_anchor
            != occurrence.source_event_indices[0]
        ):

            raise ValueError(
                "Redundant endpoint limitation has invalid occurrence reference"
            )

        field = limitation.field.value

        if (
            field not in ("start_timestamp", "queue_entry")
            or getattr(events[index], field) is not None
        ):

            raise ValueError(
                "Redundant endpoint limitation has invalid source field"
            )

        eligible_metrics = set()

        if (
            field == "start_timestamp"
            and occurrence.processing_status
            == IntervalEvidenceStatus.ELIGIBLE
        ):

            eligible_metrics.add(
                Capability.PROCESSING_DURATION
            )

        if (
            occurrence.waiting_status
            == IntervalEvidenceStatus.ELIGIBLE
        ):

            eligible_metrics.add(
                Capability.QUEUE_WAITING_TIME
            )

        if (
            not limitation.capabilities
            or not set(limitation.capabilities)
            <= eligible_metrics
        ):

            raise ValueError(
                "Redundant endpoint limitation has invalid metric scope"
            )


def _validate_temporal_population(
    context: TemporalMiningContext,
) -> None:

    populations = {
        Capability.PROCESSING_DURATION:
            context.eligible_processing_occurrences,

        Capability.QUEUE_WAITING_TIME:
            context.eligible_waiting_occurrences,
    }

    for capability, eligible in populations.items():

        assessment = (
            context.mining_context.assessment_for(capability)
        )

        coverage = assessment.coverage

        if (
            coverage is None
            or coverage.unit != EvidenceUnit.OCCURRENCE
        ):

            raise ValueError(
                "Temporal assessment requires occurrence coverage"
            )

        if coverage.eligible_count != len(eligible):

            raise ValueError(
                "Temporal coverage differs from eligible intervals"
            )

        if (
            coverage.denominator
            != context.occurrence_denominator
        ):

            raise ValueError(
                "Temporal coverage denominator differs "
                "from occurrence evidence"
            )


def _validate_limitation_inventory(
    context: TemporalMiningContext,
    quality: QualityCapabilityResult,
) -> None:
    """Verify inherited limitations against original ingestion evidence.

    The canonical inventory preserves diagnostic identity,
    occurrence references and the exact affected capability scope.
    """

    ingestion = context.mining_context.source_ingestion

    if (
        quality.quality_report.ingestion_diagnostics
        != ingestion.diagnostics
    ):

        raise ValueError(
            "Ingestion diagnostics differ from original evidence"
        )

    expected = find_redundant_endpoint_limitations(
        ingestion,
        context.occurrences,
    )

    actual = (
        context.temporal_assessment
        .redundant_endpoint_limitations
    )

    if actual != expected:

        raise ValueError(
            "Redundant endpoint limitation inventory "
            "differs from original ingestion evidence"
        )


def prepare_temporal_mining_context(
    context: MiningContext,
    quality: QualityCapabilityResult,
) -> TemporalMiningContext:
    """Bind inherited temporal assessment to mining inputs.

    The capability report may contain a validated
    implementation-status projection.

    No grouping, endpoint resolution or assessment is repeated.
    """

    if not isinstance(context, MiningContext):

        raise TypeError(
            "Expected a prepared MiningContext"
        )

    if not isinstance(quality, QualityCapabilityResult):

        raise TypeError(
            "Expected a QualityCapabilityResult"
        )

    temporal = quality.temporal_assessment

    if not isinstance(temporal, TemporalAssessmentResult):

        raise TypeError(
            "Expected a TemporalAssessmentResult"
        )

    if temporal.mapping_context != context.mapping_context:

        raise ValueError(
            "Temporal mapping context differs from mining context"
        )

    _validate_report_projection(context, quality)

    prepared = TemporalMiningContext(
        mining_context=context,
        temporal_assessment=temporal,
    )

    _validate_occurrence_references(prepared)

    _validate_temporal_population(prepared)

    _validate_limitation_inventory(
        prepared,
        quality,
    )

    return prepared
