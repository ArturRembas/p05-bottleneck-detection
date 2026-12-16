"""Explicit experimental REST response projections, not persisted artifact schemas."""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict

class Projection(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra='forbid', allow_inf_nan=False)

class ResultRef(Projection):
    analysis_id: str
    result_revision: str

class Scope(Projection):
    result: ResultRef
    case_notion: str
    canonical_event_view_ref: str
    resolved_occurrence_view_ref: str
    observation_window_ref: str

class Coverage(Projection):
    unit: str
    eligible_count: int
    denominator: int | None

class Support(Projection):
    coverage: Coverage
    distinct_case_count: int
    evidence_status: str
    limitations: tuple[str, ...]

class Assessment(Projection):
    capability: str
    evidence_status: str
    implementation_status: str
    scope: str
    rationale: str
    limitations: tuple[str, ...]
    coverage: Coverage | None

class Outcome(Projection):
    assessment: Assessment
    execution_status: str
    failure_code: str | None
    mining_evidence_id: str

class QualityProvenance(Projection):
    quality_report_ref: str
    canonical_schema_version: str
    input_sha256: str
    source_format: str
    case_notion: str
    mapping_id: str
    mapping_version: int
    timestamp_semantics: str

class Provenance(Projection):
    quality_provenance: QualityProvenance
    capability_report_ref: str
    canonical_log_fingerprint_version: str
    canonical_log_sha256: str
    mapping_fingerprint_version: str
    mapping_revision_fingerprint: str
    view: str
    algorithm_id: str
    algorithm_version: str

class Statistics(Projection):
    count: int
    sum_seconds: float
    mean_seconds: float
    median_seconds: float
    min_seconds: float
    max_seconds: float
    sample_std_seconds: float | None
    positive_count: int
    zero_count: int

class ActivityRow(Projection):
    activity: str
    candidate_occurrence_count: int
    support: Support
    statistics: Statistics | None

Metric = Literal['processing_duration', 'queue_waiting_time']

class Series(Projection):
    metric: Metric
    outcome: Outcome
    provenance: Provenance | None
    support: Support | None
    activities: tuple[ActivityRow, ...]

class ActivityPerformanceResponse(Projection):
    scope: Scope
    processing: Series
    waiting: Series

class Page(Projection):
    offset: int
    limit: int
    total: int
    next_offset: int | None

class Case(Projection):
    case_id: str
    event_count: int
    first_timestamp: datetime
    last_timestamp: datetime
    observed_span_seconds: float | None

class CaseListResponse(Projection):
    scope: Scope
    canonical_evidence_id: str
    span_outcome: Outcome
    page: Page
    cases: tuple[Case, ...]

class Event(Projection):
    source_event_index: int
    activity: str
    timestamp: datetime
    lifecycle: str | None

class Interval(Projection):
    metric: Metric
    activity: str
    source_event_indices: tuple[int, ...]
    start: datetime
    end: datetime
    duration_microseconds: int
    duration_seconds: float

class CaseDetailResponse(Projection):
    scope: Scope
    canonical_evidence_id: str
    case: Case
    span_outcome: Outcome
    processing_outcome: Outcome
    waiting_outcome: Outcome
    event_page: Page
    events: tuple[Event, ...]
    interval_page: Page
    intervals: tuple[Interval, ...]
