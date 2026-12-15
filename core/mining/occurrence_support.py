"""Shared qualitative support policy for resolved occurrence metrics.

Candidates and eligible occurrences must originate from the prepared
temporal assessment. This policy does not resolve occurrences,
calculate durations or invoke discovery algorithms.
"""

from collections import Counter

from core.mining.temporal_context import TemporalMiningContext

from core.models.capabilities import (
    Capability,
    EvidenceCoverage,
    EvidenceStatus,
    EvidenceUnit,
)

from core.models.mining import MetricSupport

from core.models.occurrence import (
    IntervalEvidenceStatus,
    OccurrenceEvidence,
)


def interval_status(
    occurrence: OccurrenceEvidence,
    metric: Capability,
) -> IntervalEvidenceStatus:

    if metric == Capability.PROCESSING_DURATION:

        return occurrence.processing_status

    return occurrence.waiting_status


def affected_occurrence_anchors(
    context: TemporalMiningContext,
    metric: Capability,
) -> set[int]:
    """Identify distinct occurrences with redundant limitations.

    Multiple invalid redundant fields or diagnostics affecting
    the same occurrence must not inflate the affected count.
    """

    return {
        item.occurrence_anchor
        for item
        in context.temporal_assessment.redundant_endpoint_limitations
        if metric in item.capabilities
    }


def build_occurrence_activity_support(
    occurrences: tuple[OccurrenceEvidence, ...],
    eligible_occurrences: tuple[OccurrenceEvidence, ...],
    metric: Capability,
    affected_anchors: set[int],
) -> MetricSupport:
    """Build local support from candidates and their eligible subset.

    Internal precondition: eligible_occurrences is the complete subset
    selected for metric from the supplied candidates.
    """

    statuses = Counter(
        interval_status(occurrence, metric)
        for occurrence in occurrences
    )

    candidate_count = len(occurrences)

    eligible_count = len(eligible_occurrences)

    unknown_denominator = any(
        occurrence.association_ambiguities
        for occurrence in occurrences
    )

    denominator = (
        None
        if unknown_denominator
        else candidate_count
    )

    limitations = []

    if unknown_denominator:

        limitations.append(
            "The activity occurrence population is not "
            "established because occurrence association "
            "is ambiguous."
        )

    for status in (
        IntervalEvidenceStatus.MISSING,
        IntervalEvidenceStatus.AMBIGUOUS,
        IntervalEvidenceStatus.CONTRADICTORY,
    ):

        count = statuses[status]

        if count:

            limitations.append(
                f"{count} candidate groups have "
                f"{status.value} interval evidence."
            )

    affected_count = sum(
        item.source_event_indices[0]
        in affected_anchors
        for item in eligible_occurrences
    )

    if affected_count:

        limitations.append(
            f"{affected_count} admissible intervals have "
            "invalid redundant endpoint evidence. "
            "Independently valid resolved endpoints are "
            "retained; invalid source values are not used."
        )

    if eligible_count == 0:

        evidence_status = EvidenceStatus.UNAVAILABLE

    elif (
        denominator is None
        or eligible_count < candidate_count
        or affected_count > 0
    ):

        evidence_status = EvidenceStatus.PARTIAL

    else:

        evidence_status = EvidenceStatus.AVAILABLE

    return MetricSupport(
        coverage=EvidenceCoverage(
            unit=EvidenceUnit.OCCURRENCE,
            eligible_count=eligible_count,
            denominator=denominator,
        ),
        distinct_case_count=len({
            item.case_id
            for item in eligible_occurrences
        }),
        evidence_status=evidence_status,
        limitations=tuple(limitations),
    )
