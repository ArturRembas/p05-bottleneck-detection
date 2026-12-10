"""Canonical event-level frequency DFG analysis.

The structural discovery is performed by the verified
PM4Py adapter. Evidence availability and limitations are
inherited from the capability assessment.

An observed directly-follows relation does not establish
causal dependency or production capacity constraints.
"""

from typing import Final

from core.mining.context import MiningContext

from core.mining.pm4py_adapter import discover_frequency_dfg

from core.models.capabilities import Capability

from core.models.mining import (
    AnalysisView,
    FrequencyDFG,
)


ALGORITHM_ID: Final[str] = "frequency-dfg"

ALGORITHM_VERSION: Final[str] = "0.1.0"


def analyze_frequency_dfg(
    context: MiningContext,
) -> FrequencyDFG:
    """Construct a validated frequency DFG.

    All canonical observations are retained.

    An unavailable adjacent-pair population may still
    produce a valid structural graph containing nodes,
    start activities and end activities but no edges.

    This function does not authorize execution or modify
    implementation status.
    """

    if not isinstance(context, MiningContext):

        raise TypeError(
            "Expected a prepared MiningContext"
        )

    discovery = discover_frequency_dfg(
        context.log
    )

    support = context.support_for(
        Capability.FREQUENCY_DFG,
        distinct_case_count=discovery.pair_case_count,
    )

    provenance = context.provenance_for(
        view=AnalysisView.CANONICAL_EVENT,
        algorithm_id=ALGORITHM_ID,
        algorithm_version=ALGORITHM_VERSION,
    )

    return FrequencyDFG(
        provenance=provenance,
        support=support,
        event_count=discovery.event_count,
        case_count=discovery.case_count,
        activities=discovery.activities,
        transitions=discovery.transitions,
        start_activities=discovery.start_activities,
        end_activities=discovery.end_activities,
    )
