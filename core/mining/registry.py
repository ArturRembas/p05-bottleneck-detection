"""Application-owned deterministic mining algorithm registry.

Implementation availability is derived from the actual
registered algorithms.

The registry is not a caller-controlled execution policy,
an authorization mechanism or a plugin-loading interface.
"""

from types import MappingProxyType

from core.mining.case_spans import (
    analyze_observed_case_spans,
)

from core.mining.frequency_dfg import (
    analyze_frequency_dfg,
)

from core.mining.inter_event_gaps import (
    analyze_inter_event_gaps,
)

from core.mining.processing_duration import (
    analyze_processing_duration,
)

from core.mining.queue_waiting_time import (
    analyze_queue_waiting_time,
)

from core.mining.repetitions import (
    analyze_observed_repetitions,
)

from core.mining.resource_grouping import (
    analyze_resource_grouping,
)

from core.mining.variants import (
    analyze_process_variants,
)

from core.models.capabilities import Capability


EVENT_ALGORITHMS = MappingProxyType({
    Capability.FREQUENCY_DFG:
        analyze_frequency_dfg,

    Capability.PROCESS_VARIANTS:
        analyze_process_variants,

    Capability.OBSERVED_REPETITIONS:
        analyze_observed_repetitions,

    Capability.INTER_EVENT_GAPS:
        analyze_inter_event_gaps,

    Capability.OBSERVED_CASE_SPAN:
        analyze_observed_case_spans,

    Capability.RESOURCE_GROUPING:
        analyze_resource_grouping,
})


OCCURRENCE_ALGORITHMS = MappingProxyType({
    Capability.PROCESSING_DURATION:
        analyze_processing_duration,

    Capability.QUEUE_WAITING_TIME:
        analyze_queue_waiting_time,
})


IMPLEMENTED_CAPABILITIES = (
    frozenset(EVENT_ALGORITHMS)
    | frozenset(OCCURRENCE_ALGORITHMS)
)


NOT_IMPLEMENTED_CAPABILITIES = (
    frozenset(Capability)
    - IMPLEMENTED_CAPABILITIES
)
