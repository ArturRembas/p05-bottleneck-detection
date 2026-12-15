"""Evidence assessment for structural and event-level analyses.

This module evaluates informational prerequisites without
executing process mining algorithms or inferring occurrences.
"""

from core.ingestion.duplicate_detection import (
    detect_potential_duplicates,
)

from core.models.capabilities import (
    Capability,
    CapabilityAssessment,
    EvidenceCoverage,
    EvidenceStatus,
    EvidenceUnit,
    ImplementationStatus,
)

from core.services.ingestion_service import IngestionResult


def _assessment(
    *,
    capability: Capability,
    unit: EvidenceUnit,
    denominator: int,
    scope: str,
    rationale: str,
    limitations: tuple[str, ...] = (),
) -> CapabilityAssessment:
    """Construct an assessment with a known evidence population."""

    if denominator == 0:
        status = EvidenceStatus.UNAVAILABLE

        limitations = (
            "No eligible observations exist in the declared view.",
            *limitations,
        )

        rationale = (
            "The relevant evidence population is empty."
        )

    elif limitations:
        status = EvidenceStatus.PARTIAL

    else:
        status = EvidenceStatus.AVAILABLE

    return CapabilityAssessment(
        capability=capability,
        evidence_status=status,
        implementation_status=(
            ImplementationStatus.NOT_IMPLEMENTED
        ),
        scope=scope,
        rationale=rationale,
        limitations=limitations,
        coverage=EvidenceCoverage(
            unit=unit,
            eligible_count=denominator,
            denominator=denominator,
        ),
    )


def assess_structural_capabilities(
    ingestion: IngestionResult,
) -> tuple[CapabilityAssessment, ...]:
    """Assess evidence for five event-level capabilities.

    The input must originate from the trusted ingestion pipeline.

    Coverage describes admissible evidence in the declared
    technical event-level view, not causal ordering or
    distinct activity occurrences.
    """

    if not isinstance(ingestion, IngestionResult):
        raise TypeError(
            "Structural assessment requires an IngestionResult"
        )

    log = ingestion.canonical_log

    if not ingestion.is_successful or log is None:
        raise ValueError(
            "Structural assessment requires successful ingestion"
        )

    event_count = len(log.events)

    case_count = len({
        event.case_id
        for event in log.events
    })

    pair_count = event_count - case_count

    observed_instants = {
        (event.case_id, event.timestamp)
        for event in log.events
    }

    has_timestamp_ties = (
        len(observed_instants) < event_count
    )

    detected_duplicates = detect_potential_duplicates(
        log.events
    )

    has_potential_duplicates = bool(
        detected_duplicates.affected_indices
    ) or any(
        issue.code == "POTENTIAL_DUPLICATE_OBSERVATION"
        for issue in ingestion.diagnostics.issues
    )

    sequence_limitations: list[str] = []

    if has_timestamp_ties:
        sequence_limitations.append(
            "Equal timestamps within a case require a "
            "technical tie-breaker. Physical or causal "
            "precedence is not established."
        )

    if has_potential_duplicates:
        sequence_limitations.append(
            "Potential duplicate observations are preserved "
            "and may affect sequence-based results."
        )

    limitations = tuple(sequence_limitations)

    return (
        _assessment(
            capability=Capability.FREQUENCY_DFG,
            unit=EvidenceUnit.ADJACENT_PAIR,
            denominator=pair_count,
            scope=(
                "Observed directly-follows relations "
                "in the canonical event-level view."
            ),
            rationale=(
                "Valid case identifiers, activity labels and "
                "reproducible within-case ordering are available."
            ),
            limitations=limitations,
        ),
        _assessment(
            capability=Capability.PROCESS_VARIANTS,
            unit=EvidenceUnit.CASE,
            denominator=case_count,
            scope=(
                "Observed event-level activity sequences per case."
            ),
            rationale=(
                "Canonical observations can be grouped into "
                "reproducibly ordered case sequences."
            ),
            limitations=limitations,
        ),
        _assessment(
            capability=Capability.OBSERVED_REPETITIONS,
            unit=EvidenceUnit.EVENT,
            denominator=event_count,
            scope=(
                "Repeated activity labels in the event-level view."
            ),
            rationale=(
                "Canonical activity labels support observation-level "
                "repetition analysis."
            ),
            limitations=(
                "Repeated observation labels do not establish "
                "distinct activity occurrences or rework.",
                *limitations,
            ),
        ),
        _assessment(
            capability=Capability.INTER_EVENT_GAPS,
            unit=EvidenceUnit.ADJACENT_PAIR,
            denominator=pair_count,
            scope=(
                "Elapsed intervals between consecutive "
                "canonical observations within each case."
            ),
            rationale=(
                "Comparable UTC timestamps are available. "
                "Observed gaps are not necessarily waiting "
                "or processing durations."
            ),
            limitations=limitations,
        ),
        _assessment(
            capability=Capability.OBSERVED_CASE_SPAN,
            unit=EvidenceUnit.CASE,
            denominator=case_count,
            scope=(
                "Elapsed time between the first and last "
                "observed instant within each case."
            ),
            rationale=(
                "Canonical UTC timestamps provide observed "
                "case boundaries. A singleton case has zero "
                "observed span, not necessarily zero lead time."
            ),
        ),
    )
