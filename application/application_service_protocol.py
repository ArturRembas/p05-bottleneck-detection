"""P05 WP-M2-07.0 / WP-M2-08 candidate application port v0.1.0.

Review draft, not an approved contract or an implementation. No HTTP, storage,
AI, authorization decisions, or analytical calculations are implemented here.
The DTOs are internal Python transfer types, not public Pydantic schemas.
Frozen dataclasses are not security controls or deep-immutability guarantees.
Core types are reused in annotations; see the accompanying contract for runtime
validation, provenance and storage requirements. Do not mount these classes as
FastAPI request or response models.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, TYPE_CHECKING

if TYPE_CHECKING:
    from core.models.capabilities import CapabilityReport
    from core.models.common import SourceFormat, TimestampSemantics
    from core.models.detection_result import DetectionResult
    from core.models.mapping import EventLogMapping
    from core.models.mining import FrequencyDFG
    from core.models.mining_outcomes import AnalysisExecutionStatus
    from core.models.validation import ValidationResult


CONTRACT_VERSION = "0.1.0-draft"


class ApplicationErrorCode(StrEnum):
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    AUTHORIZATION_DENIED = "AUTHORIZATION_DENIED"
    AUTHORIZATION_CHECK_FAILED = "AUTHORIZATION_CHECK_FAILED"
    DATASET_NOT_FOUND = "DATASET_NOT_FOUND"
    DATASET_ID_MISMATCH = "DATASET_ID_MISMATCH"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    EMPTY_FILE = "EMPTY_FILE"
    UNSUPPORTED_LOG_FORMAT = "UNSUPPORTED_LOG_FORMAT"
    SOURCE_PROFILE_INVALID = "SOURCE_PROFILE_INVALID"
    MAPPING_DOCUMENT_NOT_FOUND = "MAPPING_DOCUMENT_NOT_FOUND"
    MAPPING_REVISION_NOT_FOUND = "MAPPING_REVISION_NOT_FOUND"
    MAPPING_REVISION_MISMATCH = "MAPPING_REVISION_MISMATCH"
    INVALID_MAPPING = "INVALID_MAPPING"
    MAPPING_NOT_CONFIRMED = "MAPPING_NOT_CONFIRMED"
    APPROVAL_INVALID = "APPROVAL_INVALID"
    INGESTION_NOT_AUTHORIZED = "INGESTION_NOT_AUTHORIZED"
    INVALID_SOURCE = "INVALID_SOURCE"
    ANALYSIS_NOT_FOUND = "ANALYSIS_NOT_FOUND"
    RESULT_REVISION_MISMATCH = "RESULT_REVISION_MISMATCH"
    ANALYSIS_NOT_READY = "ANALYSIS_NOT_READY"
    EVIDENCE_NOT_FOUND = "EVIDENCE_NOT_FOUND"
    ARTIFACT_INTEGRITY_ERROR = "ARTIFACT_INTEGRITY_ERROR"
    PUBLIC_PROJECTION_UNSUPPORTED = "PUBLIC_PROJECTION_UNSUPPORTED"
    SERVICE_NOT_IMPLEMENTED = "SERVICE_NOT_IMPLEMENTED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


@dataclass(frozen=True, slots=True, kw_only=True)
class ErrorDetail:
    issue: str
    field: str | None = None
    diagnostic_code: str | None = None


class ApplicationError(Exception):
    """Safe structured exception. Never use raw exception text as message."""

    def __init__(self, code: ApplicationErrorCode, message: str, *,
                 details: tuple[ErrorDetail, ...] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


@dataclass(frozen=True, slots=True, kw_only=True)
class ActorContext:
    """Constructed by a trusted server-side identity adapter, never request JSON.

    This is not a credential and does not by itself establish authentication.
    The service must evaluate the context through trusted policy/providers.
    """
    actor_ref: str
    actor_kind: Literal["human", "service", "agent"]
    authentication_ref: str
    request_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class DatasetIdentity:
    dataset_id: str
    input_sha256: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RegisterDatasetCommand:
    source_bytes: bytes
    source_format: SourceFormat


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileAttribute:
    scope: Literal["csv_column", "xes_trace_attribute", "xes_event_attribute"]
    name: str


@dataclass(frozen=True, slots=True, kw_only=True)
class DatasetProfileView:
    identity: DatasetIdentity
    source_format: SourceFormat
    profile_ref: str
    attributes: tuple[ProfileAttribute, ...]
    # Profile parser settings are resolved server-side by this reference.
    profiling_config_ref: str


@dataclass(frozen=True, slots=True, kw_only=True)
class MappingRevisionIdentity:
    dataset: DatasetIdentity
    mapping_id: str
    mapping_version: int
    mapping_contract_version: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SubmitMappingCommand:
    dataset: DatasetIdentity
    mapping: EventLogMapping


@dataclass(frozen=True, slots=True, kw_only=True)
class MappingDraftRef:
    revision: MappingRevisionIdentity
    mapping_document_ref: str
    fingerprint_version: Literal["p05:mapping-revision:v1"]
    revision_fingerprint: str


@dataclass(frozen=True, slots=True, kw_only=True)
class MappingProposalView:
    draft: MappingDraftRef
    mapping: EventLogMapping  # proposed, reloaded from stored validated bytes
    diagnostics: ValidationResult
    status: Literal["proposed"] = "proposed"


@dataclass(frozen=True, slots=True, kw_only=True)
class MappingConfirmationView:
    draft: MappingDraftRef
    approval_ref: str
    actor_ref: str
    confirmed_at: datetime  # aware UTC, from server clock
    status: Literal["confirmed"] = "confirmed"


@dataclass(frozen=True, slots=True, kw_only=True)
class AuthorizeIngestionCommand:
    revision: MappingRevisionIdentity
    approval_ref: str


@dataclass(frozen=True, slots=True, kw_only=True)
class IngestionAuthorizationView:
    revision: MappingRevisionIdentity
    approval_ref: str
    ingestion_authorization_ref: str
    revision_fingerprint: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateAnalysisCommand:
    revision: MappingRevisionIdentity
    approval_ref: str
    ingestion_authorization_ref: str
    # No policy override in v0.1: M1 AnalysisRequest has no such field.


@dataclass(frozen=True, slots=True, kw_only=True)
class AnalysisRef:
    analysis_id: str
    result_revision: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CommittedAnalysisRef:
    analysis_id: str
    result_revision: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ArtifactRefs:
    canonical_log_ref: str
    quality_report_ref: str
    original_capability_report_ref: str
    execution_capability_report_ref: str
    mining_artifact_ref: str
    detection_artifact_ref: str
    canonical_log_sha256: str
    mapping_revision_fingerprint: str


@dataclass(frozen=True, slots=True, kw_only=True)
class AnalysisDefinitions:
    canonical_event_view_ref: str
    resolved_occurrence_view_ref: str
    observation_window_ref: str
    detector_rule_ref: str
    detector_config_ref: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SourceView:
    confirmed_mapping: MappingConfirmationView
    source_format: SourceFormat
    canonical_schema_version: str
    source_timestamp_semantics: TimestampSemantics
    case_notion: str
    normalized_timezone: Literal["UTC"]
    source_log_version: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CapabilityExecutionView:
    capability: str
    execution_status: AnalysisExecutionStatus
    failure_code: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Limitation:
    code: str
    description: str
    affected_capabilities: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class AnalysisMetadata:
    ref: CommittedAnalysisRef
    timestamp: datetime  # publication of the internal snapshot, aware UTC
    execution_status: Literal["completed", "completed_with_failures"]
    source: SourceView
    artifacts: ArtifactRefs
    definitions: AnalysisDefinitions
    event_count: int
    case_count: int
    outcomes: tuple[CapabilityExecutionView, ...]
    limitations: tuple[Limitation, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class EvidenceDescriptor:
    """Authorized revision-local metadata, never a path or a raw event payload."""
    result: CommittedAnalysisRef
    evidence_id: str
    artifact_ref: str
    description: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CandidateBinding:
    """Persisted projection identity for one actual L1/L2 target."""
    evidence_category: Literal["L1_delay_hotspot", "L2_queue_candidate"]
    target_identity: tuple[str, ...]
    candidate_id: str
    ranking_group_id: str | None
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class MetricView:
    """Application query projection, derived only from accepted Core artifacts."""
    metric: str
    value: int | float | None
    unit: str
    status: Literal["measured", "derived", "unavailable"]
    time_semantics: Literal[
        "observed_inter_event_gap", "processing_duration",
        "queue_waiting_duration", "throughput_duration", "not_applicable", "unknown"
    ]
    sample_size: int
    method: str
    evidence_ids: tuple[str, ...]
    input_fields: tuple[str, ...] = ()
    algorithm_version: str | None = None
    unavailable_reason: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class KPIView:
    metadata: AnalysisMetadata
    metrics: tuple[MetricView, ...]
    evidence: tuple[EvidenceDescriptor, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class BottleneckView:
    metadata: AnalysisMetadata
    detection: DetectionResult
    bindings: tuple[CandidateBinding, ...]
    evidence: tuple[EvidenceDescriptor, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class FrequencyDFGView:
    metadata: AnalysisMetadata
    execution_status: AnalysisExecutionStatus
    dfg: FrequencyDFG | None
    evidence: tuple[EvidenceDescriptor, ...]
    failure_code: str | None = None
    unavailable_reason: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AnalysisReportView:
    metadata: AnalysisMetadata
    original_capabilities: CapabilityReport
    execution_capabilities: CapabilityReport
    metrics: tuple[MetricView, ...]
    detection: DetectionResult
    candidate_bindings: tuple[CandidateBinding, ...]
    evidence: tuple[EvidenceDescriptor, ...]
    # No raw log, MiningResult dump, simulated output or AI interpretation.


class AnalysisService(Protocol):
    """Synchronous application port. Adapters own HTTP and async offloading.

    Every operation must authorize access in a trusted context. Read operations
    are pinned to one immutable committed result, and must not rerun analytics.
    Return values are typed application views; failures use ApplicationError.
    """

    def register_dataset(self, command: RegisterDatasetCommand, *,
                         context: ActorContext) -> DatasetProfileView: ...

    def get_dataset_profile(self, dataset: DatasetIdentity, *,
                            context: ActorContext) -> DatasetProfileView: ...

    def submit_mapping(self, command: SubmitMappingCommand, *,
                       context: ActorContext) -> MappingDraftRef: ...

    def propose_mapping(self, dataset_id: str, mapping_document_ref: str, *,
                        context: ActorContext) -> MappingProposalView: ...

    def get_mapping_document(self, dataset_id: str, mapping_document_ref: str, *,
                             context: ActorContext) -> MappingProposalView: ...

    def confirm_mapping(self, revision: MappingRevisionIdentity, *,
                        context: ActorContext) -> MappingConfirmationView: ...

    def request_ingestion_authorization(self, command: AuthorizeIngestionCommand, *,
                                        context: ActorContext) -> IngestionAuthorizationView: ...

    def create_analysis(self, command: CreateAnalysisCommand, *,
                        context: ActorContext) -> AnalysisReportView: ...

    def get_analysis(self, analysis: AnalysisRef, *,
                     context: ActorContext) -> AnalysisMetadata: ...

    def get_bottlenecks(self, analysis: AnalysisRef, *,
                        context: ActorContext) -> BottleneckView: ...

    def get_kpis(self, analysis: AnalysisRef, *,
                 context: ActorContext) -> KPIView: ...

    def get_frequency_dfg(self, analysis: AnalysisRef, *,
                          context: ActorContext) -> FrequencyDFGView: ...

    def get_analysis_report(self, analysis: AnalysisRef, *,
                            context: ActorContext) -> AnalysisReportView: ...

    def get_evidence(self, analysis: AnalysisRef, evidence_id: str, *,
                     context: ActorContext) -> EvidenceDescriptor: ...
