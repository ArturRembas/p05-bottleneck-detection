"""Shared conservative potential-duplicate detection.

Equivalent canonical observations are potentially duplicated
when at least one observation lacks an authoritative event ID.

No observation is removed or modified.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from core.models.event_log import CanonicalEvent


@dataclass(frozen=True, slots=True)
class PotentialDuplicateResult:
    """Source indices affected by potential duplicate ambiguity."""

    affected_indices: tuple[int, ...]

    warning_indices: tuple[int, ...]


def potential_duplicate_key(
    event: CanonicalEvent,
) -> tuple:
    """Return canonical observation equivalence attributes.

    Event identity is evaluated separately.
    """

    return (
        event.case_id,
        event.activity,
        event.timestamp,
        event.activity_instance_id,
        event.resource_id,
        event.lifecycle,
        event.start_timestamp,
        event.queue_entry,
    )


def detect_potential_duplicates(
    events: Iterable[CanonicalEvent],
) -> PotentialDuplicateResult:
    """Identify potentially duplicated canonical observations.

    Preconditions:
    - Canonical observations have already been validated.
    - Source event indices are unique.
    - Declared event ID uniqueness is checked separately.

    Groups containing only distinct declared event IDs are
    not considered potential duplicates by this policy.

    If an equivalent group contains unidentified observations,
    all members are affected by the association ambiguity.

    Diagnostic anchors preserve the inherited convention for
    entirely unidentified groups. In mixed groups, every
    unidentified observation is a diagnostic anchor.
    """

    groups: dict[
        tuple, list[CanonicalEvent]
    ] = defaultdict(list)

    for event in events:

        groups[
            potential_duplicate_key(event)
        ].append(event)

    affected: list[int] = []

    warnings: list[int] = []

    for members in groups.values():

        if len(members) < 2:

            continue

        anonymous = sorted(
            event.source_event_index
            for event in members
            if event.event_id is None
        )

        if not anonymous:

            continue

        affected.extend(
            event.source_event_index
            for event in members
        )

        if len(anonymous) == len(members):

            # Preserve the inherited warning convention:
            # warn on subsequent unidentified observations.

            warnings.extend(
                anonymous[1:]
            )

        else:

            # Every unidentified observation may correspond
            # to another identified or unidentified member.

            warnings.extend(
                anonymous
            )

    return PotentialDuplicateResult(
        affected_indices=tuple(sorted(affected)),
        warning_indices=tuple(sorted(warnings)),
    )
