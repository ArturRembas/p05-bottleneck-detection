"""Observed inter-event gap analysis.

Gaps are elapsed intervals between adjacent canonical
observations belonging to the same case.

They do not automatically represent queue waiting,
processing duration or capacity constraints.
"""

from collections import defaultdict
from itertools import groupby, pairwise
from typing import Final

from core.mining.context import MiningContext

from core.models.capabilities import (
    Capability,
    EvidenceCoverage,
    EvidenceStatus,
    EvidenceUnit,
)

from core.models.mining import (
    AdjacentGapEvidence,
    AnalysisView,
    InterEventGapsResult,
    MetricSupport,
    TransitionPerformance,
    duration_statistics_from_microseconds,
)


ALGORITHM_ID: Final[str] = "inter-event-gaps"
ALGORITHM_VERSION: Final[str] = "0.1.0"


def analyze_inter_event_gaps(
    context: MiningContext,
) -> InterEventGapsResult:
    """Calculate gap distributions for observed transitions.

    Canonical event ordering is preserved explicitly.
    No observations are excluded or deduplicated.

    Exact durations are derived from canonical timestamps
    using integer microsecond arithmetic.

    Global qualitative restrictions are conservatively
    retained at transition level. This does not establish
    that every transition is individually affected.
    """

    if not isinstance(context, MiningContext):
        raise TypeError(
            "Expected a prepared MiningContext"
        )

    ordered_events = sorted(
        context.log.events,
        key=lambda event: (
            event.case_id,
            event.timestamp,
            event.source_event_index,
        ),
    )

    grouped_gaps: dict[
        tuple[str, str],
        list[AdjacentGapEvidence],
    ] = defaultdict(list)

    case_count = 0

    contributing_cases = set()

    for case_id, members in groupby(
        ordered_events,
        key=lambda event: event.case_id,
    ):

        case_count += 1

        for source, target in pairwise(members):

            gap = AdjacentGapEvidence(
                case_id=case_id,
                source_activity=source.activity,
                target_activity=target.activity,
                source_event_index=source.source_event_index,
                target_event_index=target.source_event_index,
                source_timestamp=source.timestamp,
                target_timestamp=target.timestamp,
            )

            grouped_gaps[gap.transition].append(gap)

            contributing_cases.add(case_id)

    support = context.support_for(
        Capability.INTER_EVENT_GAPS,
        distinct_case_count=len(contributing_cases),
    )

    limitations = support.limitations

    if support.evidence_status == EvidenceStatus.PARTIAL:

        limitations = (
            *limitations,
            "Log-level restrictions are conservatively retained "
            "for this transition; target-local attribution "
            "has not been established.",
        )

    transitions = []

    for (source, target), evidence in sorted(
        grouped_gaps.items()
    ):

        intervals = tuple(evidence)

        count = len(intervals)

        target_support = MetricSupport(
            coverage=EvidenceCoverage(
                unit=EvidenceUnit.ADJACENT_PAIR,
                eligible_count=count,
                denominator=count,
            ),
            distinct_case_count=len({
                gap.case_id for gap in intervals
            }),
            evidence_status=support.evidence_status,
            limitations=limitations,
        )

        statistics = duration_statistics_from_microseconds(
            gap.duration_microseconds
            for gap in intervals
        )

        assert statistics is not None

        transitions.append(
            TransitionPerformance(
                source_activity=source,
                target_activity=target,
                support=target_support,
                statistics=statistics,
                evidence=intervals,
            )
        )

    provenance = context.provenance_for(
        view=AnalysisView.CANONICAL_EVENT,
        algorithm_id=ALGORITHM_ID,
        algorithm_version=ALGORITHM_VERSION,
    )

    return InterEventGapsResult(
        provenance=provenance,
        support=support,
        event_count=len(context.log.events),
        case_count=case_count,
        transitions=tuple(transitions),
    )
