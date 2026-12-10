"""Deterministic consistency checks for observed temporal endpoints.

These checks preserve all canonical observations.

Temporal consistency is necessary but not sufficient
for analytical admissibility or occurrence correlation.
"""

from datetime import datetime

from core.models.common import Lifecycle, TimestampSemantics
from core.models.event_log import CanonicalEvent, CanonicalEventLog

from core.models.validation import (
    ValidationIssue,
    ValidationResult,
    ValidationSeverity,
)


def assess_temporal_consistency(
    log: CanonicalEventLog,
) -> ValidationResult:
    """Identify contradictory inline temporal evidence.

    No endpoint is inferred from adjacent events.

    No lifecycle pairing, duration calculation, correction
    or event exclusion is performed.
    """

    issues: list[ValidationIssue] = []

    semantics = log.metadata.timestamp_semantics

    def add_warning(
        event: CanonicalEvent,
        field: str,
        code: str,
        message: str,
    ) -> None:

        issues.append(
            ValidationIssue(
                code=code,
                message=message,
                severity=ValidationSeverity.WARNING,
                location=(
                    "records",
                    event.source_event_index,
                    field,
                ),
            )
        )

    for event in log.events:

        queue = event.queue_entry

        start = event.start_timestamp

        completion: datetime | None = None

        # Interpret the primary timestamp only under
        # explicitly declared completion semantics.

        if semantics == TimestampSemantics.COMPLETION:

            if event.lifecycle in (
                None,
                Lifecycle.COMPLETE,
            ):

                completion = event.timestamp

            else:

                add_warning(
                    event,
                    "lifecycle",
                    "COMPLETION_LIFECYCLE_AMBIGUITY",
                    "The lifecycle value does not support "
                    "an unambiguous completion interpretation.",
                )

        elif (
            semantics == TimestampSemantics.LIFECYCLE
            and event.lifecycle == Lifecycle.COMPLETE
        ):

            completion = event.timestamp

        # Check explicitly observed queue/start endpoints.

        if (
            queue is not None
            and start is not None
            and queue > start
        ):

            add_warning(
                event,
                "queue_entry",
                "QUEUE_ENTRY_AFTER_START",
                "The observed queue entry is later "
                "than the observed service start.",
            )

        # Check start/completion ordering only when
        # the primary timestamp has completion semantics.

        if (
            start is not None
            and completion is not None
            and completion < start
        ):

            add_warning(
                event,
                "start_timestamp",
                "COMPLETION_BEFORE_START",
                "The observed completion is earlier "
                "than the observed service start.",
            )

        # A queue/completion contradiction can also be
        # identified when the service start is missing.

        if (
            queue is not None
            and completion is not None
            and queue > completion
        ):

            add_warning(
                event,
                "queue_entry",
                "QUEUE_ENTRY_AFTER_COMPLETION",
                "The observed queue entry is later "
                "than the observed completion.",
            )

    return ValidationResult(
        issues=tuple(issues)
    )
