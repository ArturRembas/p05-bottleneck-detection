"""Deterministic grouping of candidate occurrence observations.

Grouping preserves source observations and explicitly reports
uncertain associations. It does not resolve temporal endpoints.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass

from core.ingestion.duplicate_detection import (
    detect_potential_duplicates,
)

from core.models.common import Lifecycle, TimestampSemantics
from core.models.event_log import CanonicalEvent
from core.services.ingestion_service import IngestionResult


@dataclass(frozen=True, slots=True)
class OccurrenceGroup:
    """Internal candidate group, not a verified occurrence."""

    events: tuple[CanonicalEvent, ...]

    association_ambiguities: tuple[str, ...] = ()

    @property
    def case_id(self) -> str:
        return self.events[0].case_id

    @property
    def activity(self) -> str:
        return self.events[0].activity

    @property
    def activity_instance_id(self) -> str | None:
        return self.events[0].activity_instance_id

    @property
    def source_event_indices(self) -> tuple[int, ...]:
        return tuple(
            event.source_event_index
            for event in self.events
        )


def _identity_key(event: CanonicalEvent) -> tuple:
    """Declared candidate occurrence identity."""

    return (
        event.case_id,
        event.activity,
        event.activity_instance_id,
    )


def group_occurrence_candidates(
    ingestion: IngestionResult,
) -> tuple[OccurrenceGroup, ...]:
    """Partition canonical observations into candidate groups.

    Cross-observation association is permitted only through
    the explicitly declared occurrence correlation rule.

    Missing identity and potential duplicates are retained
    as limitations instead of being silently resolved.
    """

    if not isinstance(ingestion, IngestionResult):

        raise TypeError(
            "Occurrence grouping requires an IngestionResult"
        )

    log = ingestion.canonical_log

    if not ingestion.is_successful or log is None:

        raise ValueError(
            "Occurrence grouping requires successful ingestion"
        )

    context = ingestion.mapping_context

    if context is None:

        raise ValueError(
            "Occurrence grouping requires a verified mapping context"
        )

    context.assert_matches_log(log)

    semantics = context.timestamp_semantics

    has_rule = (
        context.correlation_rule == "case_activity_instance"
    )

    events = sorted(
        log.events,
        key=lambda event: event.source_event_index,
    )

    identity_counts = Counter(
        _identity_key(event)
        for event in events
        if event.activity_instance_id is not None
    )

    duplicate_indices = set(
        detect_potential_duplicates(events).affected_indices
    )

    missing_identity_scopes = {
        (event.case_id, event.activity)
        for event in events
        if event.activity_instance_id is None
    }

    grouped = defaultdict(list)

    for event in events:

        if has_rule and event.activity_instance_id is not None:

            key = (
                "correlated",
                *_identity_key(event),
            )

        else:

            key = (
                "individual",
                event.source_event_index,
            )

        grouped[key].append(event)

    result: list[OccurrenceGroup] = []

    for members in grouped.values():

        first = members[0]

        ambiguities: list[str] = []

        if has_rule:

            if first.activity_instance_id is None:

                ambiguities.append(
                    "MISSING_ACTIVITY_INSTANCE_ID"
                )

            elif (
                first.case_id,
                first.activity,
            ) in missing_identity_scopes:

                ambiguities.append(
                    "POSSIBLE_UNKEYED_OCCURRENCE_MEMBERS"
                )

        else:

            if semantics == TimestampSemantics.LIFECYCLE:

                ambiguities.append(
                    "LIFECYCLE_CORRELATION_RULE_REQUIRED"
                )

            if (
                first.activity_instance_id is not None
                and identity_counts[_identity_key(first)] > 1
            ):

                ambiguities.append(
                    "REPEATED_INSTANCE_ID_WITHOUT_RULE"
                )

            if (
                semantics == TimestampSemantics.COMPLETION
                and first.lifecycle not in (
                    None,
                    Lifecycle.COMPLETE,
                )
            ) or (
                semantics == TimestampSemantics.START
                and first.lifecycle not in (
                    None,
                    Lifecycle.START,
                )
            ):

                ambiguities.append(
                    "INLINE_OBSERVATION_SEMANTICS_AMBIGUOUS"
                )

        if semantics in (
            TimestampSemantics.UNKNOWN,
            TimestampSemantics.OTHER_OBSERVED,
        ):

            ambiguities.append(
                "OCCURRENCE_SEMANTICS_NOT_ESTABLISHED"
            )

        if any(
            event.source_event_index in duplicate_indices
            for event in members
        ):

            ambiguities.append(
                "POTENTIAL_DUPLICATE_ASSOCIATION"
            )

        result.append(
            OccurrenceGroup(
                events=tuple(members),
                association_ambiguities=tuple(ambiguities),
            )
        )

    return tuple(result)
