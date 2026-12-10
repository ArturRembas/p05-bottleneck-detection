"""Observed case-span analysis.

Case spans represent elapsed windows between the first and
last canonical observations of each case.

They do not necessarily represent complete process lead time,
active processing duration or queue waiting time.
"""

from itertools import groupby
from typing import Final

from core.mining.context import MiningContext

from core.models.capabilities import Capability

from core.models.mining import (
    AnalysisView,
    CaseSpan,
    CaseSpanResult,
    duration_statistics_from_microseconds,
)


ALGORITHM_ID: Final[str] = "observed-case-span"
ALGORITHM_VERSION: Final[str] = "0.1.0"


def analyze_observed_case_spans(
    context: MiningContext,
) -> CaseSpanResult:
    """Calculate observed spans for all canonical cases.

    Every canonical observation is retained.

    Singleton cases and cases with coincident timestamps
    contribute genuine zero-duration samples.

    Evidence availability and limitations are inherited
    from the corresponding capability assessment.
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

    spans = []

    for case_id, members in groupby(
        ordered_events,
        key=lambda event: event.case_id,
    ):

        events = tuple(members)

        first = events[0]

        last = events[-1]

        spans.append(
            CaseSpan(
                case_id=case_id,
                event_count=len(events),
                first_event_index=first.source_event_index,
                last_event_index=last.source_event_index,
                first_timestamp=first.timestamp,
                last_timestamp=last.timestamp,
            )
        )

    case_count = len(spans)

    support = context.support_for(
        Capability.OBSERVED_CASE_SPAN,
        distinct_case_count=case_count,
    )

    statistics = duration_statistics_from_microseconds(
        span.duration_microseconds
        for span in spans
    )

    assert statistics is not None

    provenance = context.provenance_for(
        view=AnalysisView.CANONICAL_EVENT,
        algorithm_id=ALGORITHM_ID,
        algorithm_version=ALGORITHM_VERSION,
    )

    return CaseSpanResult(
        provenance=provenance,
        support=support,
        event_count=len(context.log.events),
        case_count=case_count,
        statistics=statistics,
        spans=tuple(spans),
    )
