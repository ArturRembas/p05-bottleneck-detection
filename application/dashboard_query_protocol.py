"""WP-M2-07.11a review candidate; no operational implementation.
Internal transfer types, not public REST models. Original port unchanged.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from application.application_service_protocol import (
    ActorContext, AnalysisRef, AnalysisService, CommittedAnalysisRef,
)
from core.models.capabilities import CapabilityAssessment, Capability
from core.models.mining import DurationStatistics, MetricSupport, MiningProvenance
from core.models.mining_outcomes import AnalysisExecutionStatus
from core.models.common import Lifecycle

DASHBOARD_CONTRACT_VERSION = "0.2.0-draft"
DEFAULT_PAGE_LIMIT = 100
MAX_PAGE_LIMIT = 200


@dataclass(frozen=True, slots=True, kw_only=True)
class PageWindow:
    offset: int = 0
    limit: int = DEFAULT_PAGE_LIMIT


@dataclass(frozen=True, slots=True, kw_only=True)
class PageInfo:
    offset: int
    limit: int
    total: int
    next_offset: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class QueryScope:
    result: CommittedAnalysisRef
    case_notion: str
    canonical_event_view_ref: str
    resolved_occurrence_view_ref: str
    observation_window_ref: str


@dataclass(frozen=True, slots=True, kw_only=True)
class OutcomeView:
    assessment: CapabilityAssessment
    execution_status: AnalysisExecutionStatus
    failure_code: str | None
    mining_evidence_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ActivityTimingRow:
    activity: str
    candidate_occurrence_count: int
    support: MetricSupport
    statistics: DurationStatistics | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ActivityTimingSeries:
    metric: Literal[Capability.PROCESSING_DURATION, Capability.QUEUE_WAITING_TIME]
    outcome: OutcomeView
    provenance: MiningProvenance | None
    support: MetricSupport | None
    activities: tuple[ActivityTimingRow, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class ActivityPerformanceView:
    scope: QueryScope
    processing: ActivityTimingSeries
    waiting: ActivityTimingSeries


@dataclass(frozen=True, slots=True, kw_only=True)
class CaseSummary:
    case_id: str
    event_count: int
    first_timestamp: datetime
    last_timestamp: datetime
    observed_span_seconds: float | None


@dataclass(frozen=True, slots=True, kw_only=True)
class CaseListView:
    scope: QueryScope
    canonical_evidence_id: str
    span_outcome: OutcomeView
    page: PageInfo
    cases: tuple[CaseSummary, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class EventObservationView:
    source_event_index: int
    activity: str
    timestamp: datetime
    lifecycle: Lifecycle | None


@dataclass(frozen=True, slots=True, kw_only=True)
class EligibleIntervalView:
    metric: Literal[Capability.PROCESSING_DURATION, Capability.QUEUE_WAITING_TIME]
    activity: str
    source_event_indices: tuple[int, ...]
    start: datetime
    end: datetime
    duration_microseconds: int
    duration_seconds: float


@dataclass(frozen=True, slots=True, kw_only=True)
class CaseDetailView:
    scope: QueryScope
    canonical_evidence_id: str
    case: CaseSummary
    span_outcome: OutcomeView
    processing_outcome: OutcomeView
    waiting_outcome: OutcomeView
    event_page: PageInfo
    events: tuple[EventObservationView, ...]
    interval_page: PageInfo
    intervals: tuple[EligibleIntervalView, ...]


class DashboardAnalysisService(AnalysisService, Protocol):
    """Additive read-only port; existing adapters may retain AnalysisService."""

    def get_activity_performance(self, analysis: AnalysisRef, *,
                                 context: ActorContext) -> ActivityPerformanceView: ...

    def list_cases(self, analysis: AnalysisRef, *, context: ActorContext,
                   page: PageWindow = PageWindow()) -> CaseListView: ...

    def get_case_detail(self, analysis: AnalysisRef, case_id: str, *,
                        context: ActorContext,
                        event_page: PageWindow = PageWindow(),
                        interval_page: PageWindow = PageWindow()) -> CaseDetailView: ...
