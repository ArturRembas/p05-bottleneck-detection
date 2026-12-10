"""Observed activity-label repetitions.

The algorithm counts repeated canonical observation labels
within each case. It does not infer distinct activity
occurrences or classify observations as defective rework.
"""

from collections import defaultdict
from typing import Final

from core.mining.context import MiningContext

from core.models.capabilities import Capability
from core.models.mining import (
    AnalysisView,
    ObservedRepetition,
    ObservedRepetitionsResult,
)


ALGORITHM_ID: Final[str] = "observed-repetitions"
ALGORITHM_VERSION: Final[str] = "0.1.0"


def analyze_observed_repetitions(
    context: MiningContext,
) -> ObservedRepetitionsResult:
    """Identify repeated observation labels within cases.

    Every canonical observation contributes to the analyzed
    population. Potential duplicates are retained.

    The absence of repeated labels is a valid result, not
    an unavailable analysis.
    """

    if not isinstance(context, MiningContext):
        raise TypeError(
            "Expected a prepared MiningContext"
        )

    groups: dict[
        tuple[str, str],
        list[int],
    ] = defaultdict(list)

    case_ids = set()

    for event in context.log.events:

        case_ids.add(event.case_id)

        groups[
            (event.case_id, event.activity)
        ].append(
            event.source_event_index
        )

    repetitions = tuple(
        ObservedRepetition(
            case_id=case_id,
            activity=activity,
            source_event_indices=tuple(
                sorted(indices)
            ),
        )
        for (case_id, activity), indices
        in sorted(groups.items())
        if len(indices) > 1
    )

    support = context.support_for(
        Capability.OBSERVED_REPETITIONS,
        distinct_case_count=len(case_ids),
    )

    provenance = context.provenance_for(
        view=AnalysisView.CANONICAL_EVENT,
        algorithm_id=ALGORITHM_ID,
        algorithm_version=ALGORITHM_VERSION,
    )

    return ObservedRepetitionsResult(
        provenance=provenance,
        support=support,
        event_count=len(context.log.events),
        case_count=len(case_ids),
        repetitions=repetitions,
    )
