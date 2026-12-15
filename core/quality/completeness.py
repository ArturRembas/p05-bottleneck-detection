"""Deterministic assessment of canonical field presence."""

from core.models.event_log import CanonicalEventLog

from core.models.quality import (
    CanonicalField,
    FieldCompleteness,
)


def assess_completeness(
    log: CanonicalEventLog,
) -> tuple[FieldCompleteness, ...]:
    """Assess canonical value presence without semantic inference.

    Missing optional values do not automatically constitute
    quality errors.

    A present value does not establish analytical admissibility.
    """

    observation_count = len(log.events)

    present_counts = {
        field: 0
        for field in CanonicalField
    }

    for event in log.events:

        for field in CanonicalField:

            if getattr(event, field.value) is not None:

                present_counts[field] += 1

    return tuple(
        FieldCompleteness(
            field=field,
            observation_count=observation_count,
            present_count=present_counts[field],
            missing_count=(
                observation_count - present_counts[field]
            ),
        )
        for field in CanonicalField
    )
