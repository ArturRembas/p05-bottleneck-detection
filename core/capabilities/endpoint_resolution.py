"""Resolve observed temporal endpoints for candidate occurrences.

Endpoint resolution uses the verified mapping semantics and
preserves the provenance of every interpreted temporal value.

No duration calculation, imputation or implicit pairing is
performed.
"""

from core.capabilities.occurrence_grouping import (
    OccurrenceGroup,
    group_occurrence_candidates,
)

from core.models.common import Lifecycle, TimestampSemantics

from core.models.event_log import CanonicalEvent

from core.models.occurrence import (
    EndpointEvidence,
    EndpointField,
    EndpointObservation,
    EndpointStatus,
    OccurrenceEvidence,
)

from core.services.ingestion_service import IngestionResult


def _resolve_endpoint(
    observations: list[EndpointObservation],
) -> EndpointEvidence:
    """Resolve concordant evidence without hiding duplicates."""

    if not observations:

        return EndpointEvidence(
            status=EndpointStatus.MISSING,
        )

    ordered = tuple(
        sorted(
            observations,
            key=lambda item: (
                item.source_event_index,
                item.field.value,
            ),
        )
    )

    primary_count = sum(
        item.field == EndpointField.TIMESTAMP
        for item in ordered
    )

    distinct_instants = {
        item.timestamp
        for item in ordered
    }

    if primary_count > 1 or len(distinct_instants) > 1:

        status = EndpointStatus.AMBIGUOUS

    else:

        status = EndpointStatus.RESOLVED

    return EndpointEvidence(
        status=status,
        observations=ordered,
    )


def _primary_role(
    event: CanonicalEvent,
    semantics: TimestampSemantics,
) -> str | None:
    """Interpret the primary timestamp conservatively."""

    if semantics == TimestampSemantics.COMPLETION:

        if event.lifecycle in (None, Lifecycle.COMPLETE):
            return "completion"

    elif semantics == TimestampSemantics.START:

        if event.lifecycle in (None, Lifecycle.START):
            return "start"

    elif semantics == TimestampSemantics.LIFECYCLE:

        return {
            Lifecycle.QUEUE_ENTRY: "queue_entry",
            Lifecycle.START: "start",
            Lifecycle.COMPLETE: "completion",
        }.get(event.lifecycle)

    return None


def _resolve_group(
    group: OccurrenceGroup,
    semantics: TimestampSemantics,
) -> OccurrenceEvidence:

    candidates: dict[str, list[EndpointObservation]] = {
        "queue_entry": [],
        "start": [],
        "completion": [],
    }

    ambiguities = list(
        group.association_ambiguities
    )

    for event in group.events:

        index = event.source_event_index

        # Preserve explicitly observed inline endpoints.

        if event.queue_entry is not None:

            candidates["queue_entry"].append(
                EndpointObservation(
                    source_event_index=index,
                    field=EndpointField.QUEUE_ENTRY,
                    timestamp=event.queue_entry,
                )
            )

        if event.start_timestamp is not None:

            candidates["start"].append(
                EndpointObservation(
                    source_event_index=index,
                    field=EndpointField.START_TIMESTAMP,
                    timestamp=event.start_timestamp,
                )
            )

        # Interpret the primary observation only according
        # to its verified temporal semantics.

        role = _primary_role(event, semantics)

        if role is not None:

            candidates[role].append(
                EndpointObservation(
                    source_event_index=index,
                    field=EndpointField.TIMESTAMP,
                    timestamp=event.timestamp,
                )
            )

        elif semantics == TimestampSemantics.LIFECYCLE:

            ambiguities.append(
                "UNRESOLVED_LIFECYCLE_TRANSITION"
            )

        elif semantics in (
            TimestampSemantics.COMPLETION,
            TimestampSemantics.START,
        ):

            ambiguities.append(
                "INLINE_OBSERVATION_SEMANTICS_AMBIGUOUS"
            )

    # Repeated primary transitions may indicate that
    # multiple occurrences share the same identifier.

    for role, observations in candidates.items():

        primary_count = sum(
            item.field == EndpointField.TIMESTAMP
            for item in observations
        )

        if primary_count > 1:

            ambiguities.append(
                f"DUPLICATE_PRIMARY_{role.upper()}"
            )

    return OccurrenceEvidence(
        case_id=group.case_id,
        activity=group.activity,
        activity_instance_id=group.activity_instance_id,
        source_event_indices=group.source_event_indices,
        queue_entry=_resolve_endpoint(
            candidates["queue_entry"]
        ),
        start=_resolve_endpoint(
            candidates["start"]
        ),
        completion=_resolve_endpoint(
            candidates["completion"]
        ),
        association_ambiguities=tuple(
            dict.fromkeys(ambiguities)
        ),
    )


def resolve_occurrence_evidence(
    ingestion: IngestionResult,
) -> tuple[OccurrenceEvidence, ...]:
    """Resolve endpoint evidence from a trusted ingestion result.

    Candidate grouping verifies the ingestion outcome and the
    binding between the canonical log and mapping context.

    The resulting evidence does not establish authorization
    for subsequent analytical execution.
    """

    groups = group_occurrence_candidates(ingestion)

    context = ingestion.mapping_context

    # Successful grouping guarantees a mapping context.

    assert context is not None

    return tuple(
        _resolve_group(
            group,
            context.timestamp_semantics,
        )
        for group in groups
    )
