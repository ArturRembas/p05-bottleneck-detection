"""Quality diagnostics for resolved candidate occurrence evidence.

This component reports occurrence-level anomalies without
modifying observations or deriving numerical durations.

Missing optional endpoints are represented by evidence status
and capability limitations rather than unconditional warnings.
"""

from core.models.occurrence import (
    EndpointStatus,
    OccurrenceEvidence,
)

from core.models.validation import (
    ValidationIssue,
    ValidationResult,
    ValidationSeverity,
)


def assess_occurrence_quality(
    occurrences: tuple[OccurrenceEvidence, ...],
) -> ValidationResult:
    """Assess quality limitations in resolved occurrence evidence.

    The input is expected to originate from the trusted
    occurrence resolution pipeline.

    Diagnostic locations use the first source event index
    as an occurrence anchor, not as the sole affected record.
    Detailed endpoint provenance remains in OccurrenceEvidence.
    """

    issues: list[ValidationIssue] = []

    for occurrence in occurrences:

        anchor = occurrence.source_event_indices[0]

        def add_warning(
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
                        anchor,
                        "occurrence",
                        field,
                    ),
                )
            )

        if occurrence.association_ambiguities:

            add_warning(
                "association",
                "OCCURRENCE_ASSOCIATION_AMBIGUITY",
                "Candidate observations cannot be "
                "unambiguously associated with one occurrence. "
                "Detailed reasons remain in occurrence evidence.",
            )

        for role, evidence in (
            ("queue_entry", occurrence.queue_entry),
            ("start", occurrence.start),
            ("completion", occurrence.completion),
        ):

            if evidence.status == EndpointStatus.AMBIGUOUS:

                add_warning(
                    role,
                    "OCCURRENCE_ENDPOINT_AMBIGUITY",
                    "Competing candidate endpoint observations "
                    "prevent an unambiguous resolution.",
                )

        # Do not interpret temporal ordering across observations
        # whose association with one occurrence is uncertain.

        if occurrence.association_ambiguities:

            continue

        queue = occurrence.queue_entry.instant

        start = occurrence.start.instant

        completion = occurrence.completion.instant

        if (
            queue is not None
            and start is not None
            and queue > start
        ):

            add_warning(
                "queue_entry",
                "OCCURRENCE_QUEUE_ENTRY_AFTER_START",
                "Resolved queue entry is later than "
                "resolved service start.",
            )

        if (
            start is not None
            and completion is not None
            and completion < start
        ):

            add_warning(
                "completion",
                "OCCURRENCE_COMPLETION_BEFORE_START",
                "Resolved completion is earlier than "
                "resolved service start.",
            )

        if (
            queue is not None
            and completion is not None
            and queue > completion
        ):

            add_warning(
                "queue_entry",
                "OCCURRENCE_QUEUE_ENTRY_AFTER_COMPLETION",
                "Resolved queue entry is later than "
                "resolved completion.",
            )

    return ValidationResult(
        issues=tuple(issues)
    )
