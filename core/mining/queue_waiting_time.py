"""Observed occurrence queue waiting-time analysis.

Queue waiting time is elapsed time between resolved queue
entry and service start endpoints of the same eligible
occurrence.

It does not establish queue length, resource utilization,
capacity saturation or the cause of an observed delay.
"""

from core.mining.occurrence_performance import (
    analyze_occurrence_performance,
)

from core.mining.temporal_context import TemporalMiningContext

from core.models.capabilities import Capability

from core.models.mining import OccurrencePerformanceResult


def analyze_queue_waiting_time(
    context: TemporalMiningContext,
) -> OccurrencePerformanceResult:
    """Calculate queue waiting-time distributions by activity."""

    return analyze_occurrence_performance(
        context,
        Capability.QUEUE_WAITING_TIME,
    )
