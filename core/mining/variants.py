"""Observed process variants in the canonical event view.

Variant discovery is delegated to the verified PM4Py adapter.
Evidence availability and limitations are inherited from
the capability assessment.

Observed variants do not establish complete process traces
or causal dependencies.
"""

from typing import Final

from core.mining.context import MiningContext
from core.mining.pm4py_adapter import discover_process_variants

from core.models.capabilities import Capability
from core.models.mining import (
    AnalysisView,
    ProcessVariantsResult,
)


ALGORITHM_ID: Final[str] = "process-variants"
ALGORITHM_VERSION: Final[str] = "0.1.0"


def analyze_process_variants(
    context: MiningContext,
) -> ProcessVariantsResult:
    """Construct the complete observed variant inventory."""

    if not isinstance(context, MiningContext):
        raise TypeError(
            "Expected a prepared MiningContext"
        )

    discovery = discover_process_variants(
        context.log
    )

    support = context.support_for(
        Capability.PROCESS_VARIANTS,
        distinct_case_count=discovery.case_count,
    )

    provenance = context.provenance_for(
        view=AnalysisView.CANONICAL_EVENT,
        algorithm_id=ALGORITHM_ID,
        algorithm_version=ALGORITHM_VERSION,
    )

    return ProcessVariantsResult(
        provenance=provenance,
        support=support,
        event_count=discovery.event_count,
        case_count=discovery.case_count,
        variants=discovery.variants,
    )
