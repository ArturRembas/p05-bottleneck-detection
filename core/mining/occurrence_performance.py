"""Shared occurrence-level temporal aggregation engine.

Occurrence association and endpoint resolution are inherited
from the prepared temporal assessment.

This engine calculates descriptive distributions without
reconstructing occurrences, filtering admissible samples
or inferring production capacity constraints.
"""

from collections import defaultdict
from typing import Final

from core.mining.occurrence_support import (
    affected_occurrence_anchors as _affected_occurrence_anchors,
    build_occurrence_activity_support,
    interval_status as _interval_status,
)

from core.mining.temporal_context import (
    TEMPORAL_CAPABILITIES,
    TemporalMiningContext,
)

from core.models.capabilities import Capability

from core.models.mining import (
    ActivityPerformance,
    AnalysisView,
    OccurrenceIntervalEvidence,
    OccurrencePerformanceResult,
    duration_statistics_from_microseconds,
)

from core.models.occurrence import (
    IntervalEvidenceStatus,
    OccurrenceEvidence,
)


ALGORITHM_VERSION: Final[str] = "0.1.0"


def _activity_performance(
    activity: str,
    occurrences: tuple[OccurrenceEvidence, ...],
    metric: Capability,
    affected_anchors: set[int],
) -> ActivityPerformance:

    evidence = tuple(
        OccurrenceIntervalEvidence(
            metric=metric,
            occurrence=occurrence,
        )
        for occurrence in occurrences
        if _interval_status(occurrence, metric)
        == IntervalEvidenceStatus.ELIGIBLE
    )

    candidate_count = len(occurrences)

    support = build_occurrence_activity_support(
        occurrences,
        tuple(item.occurrence for item in evidence),
        metric,
        affected_anchors,
    )

    statistics = duration_statistics_from_microseconds(
        item.duration_microseconds
        for item in evidence
    )

    return ActivityPerformance(
        activity=activity,
        metric=metric,
        candidate_occurrence_count=candidate_count,
        support=support,
        statistics=statistics,
        evidence=evidence,
    )


def analyze_occurrence_performance(
    context: TemporalMiningContext,
    metric: Capability,
) -> OccurrencePerformanceResult:
    """Calculate one occurrence-level temporal metric.

    The global support is inherited unchanged from the
    corresponding capability assessment.

    Target support is derived from structured local evidence.
    Global restrictions remain applicable to the overall
    analytical result.

    Processing and waiting eligibility are evaluated
    independently using the inherited occurrence statuses.
    """

    if not isinstance(context, TemporalMiningContext):

        raise TypeError(
            "Expected a prepared TemporalMiningContext"
        )

    if (
        not isinstance(metric, Capability)
        or metric not in TEMPORAL_CAPABILITIES
    ):

        raise ValueError(
            "Unsupported occurrence performance metric"
        )

    mining = context.mining_context

    groups: dict[
        str,
        list[OccurrenceEvidence],
    ] = defaultdict(list)

    for occurrence in context.occurrences:

        groups[occurrence.activity].append(
            occurrence
        )

    affected_anchors = _affected_occurrence_anchors(
        context,
        metric,
    )

    activities = tuple(
        _activity_performance(
            activity,
            tuple(sorted(
                occurrences,
                key=lambda item: item.source_event_indices,
            )),
            metric,
            affected_anchors,
        )
        for activity, occurrences
        in sorted(groups.items())
    )

    contributing_cases = {
        interval.occurrence.case_id
        for activity in activities
        for interval in activity.evidence
    }

    support = mining.support_for(
        metric,
        distinct_case_count=len(contributing_cases),
    )

    provenance = mining.provenance_for(
        view=AnalysisView.RESOLVED_OCCURRENCE,
        algorithm_id=metric.value.replace("_", "-"),
        algorithm_version=ALGORITHM_VERSION,
    )

    return OccurrencePerformanceResult(
        provenance=provenance,
        metric=metric,
        support=support,
        event_count=len(mining.log.events),
        case_count=len({
            event.case_id
            for event in mining.log.events
        }),
        candidate_occurrence_count=(
            context.candidate_occurrence_count
        ),
        activities=activities,
    )
