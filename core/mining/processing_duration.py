"""Observed occurrence processing-duration analysis.

Processing duration is elapsed time between resolved start
and completion endpoints of the same eligible occurrence.

It does not necessarily represent continuous active work,
resource utilization or production capacity.
"""

from core.mining.occurrence_performance import (
    analyze_occurrence_performance,
)

from core.mining.temporal_context import TemporalMiningContext

from core.models.capabilities import Capability

from core.models.mining import OccurrencePerformanceResult


def analyze_processing_duration(
    context: TemporalMiningContext,
) -> OccurrencePerformanceResult:
    """Calculate processing-duration distributions by activity."""

    return analyze_occurrence_performance(
        context,
        Capability.PROCESSING_DURATION,
    )
