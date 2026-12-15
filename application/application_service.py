"""WP-M2-07.8 candidate: one synchronous application facade per runtime.

Construct exclusively in trusted server startup. No transport authentication or client
credential verification is performed here. The injected ports must be trusted.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from application.application_service_protocol import (
    ActorContext, AnalysisService, AnalysisRef, AnalysisMetadata, AnalysisReportView,
    AuthorizeIngestionCommand, BottleneckView, CreateAnalysisCommand,
    DatasetIdentity, DatasetProfileView, EvidenceDescriptor, FrequencyDFGView,
    IngestionAuthorizationView, KPIView, MappingConfirmationView, MappingDraftRef,
    MappingProposalView, MappingRevisionIdentity, RegisterDatasetCommand,
    SubmitMappingCommand,
)
from application.analysis_service import DeterministicAnalysisService
from application.authorization import (
    AccessPolicy, Action, AuthorizationService, IdentityProvider,
    InMemoryAccessPolicy, InMemoryIdentityProvider, Session,
)
from application.dataset_service import DatasetService, DEFAULT_MAX_PROFILE_ATTRIBUTES
from application.dashboard_query_protocol import (ActivityPerformanceView, DashboardAnalysisService,
    CaseListView, CaseDetailView, PageWindow)
from application.domain_validation import MAX_SOURCE_BYTES, require_same_dataset
from application.mapping_service import MappingService
from application.repository import ArtifactRepository, InMemoryArtifactRepository
from application.result_query_service import ResultQueryService
from application.resource_limits import RetentionLimits
from core.ingestion.source_reader import SourceReaderRegistry
from core.models.detection import DetectionPolicy
from core.models.mapping import CsvParsingSettings


class ApplicationService:
    """Concrete structural implementation of the unchanged AnalysisService port.

    One instance owns one authority; mapping references reside in the repository. Keep it alive for
    the lifetime of the volatile runtime. Do not construct it per request.
    """

    def __init__(self, *, repository: ArtifactRepository,
                 identities: IdentityProvider, policy: AccessPolicy,
                 source_readers: SourceReaderRegistry,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 grant_ttl: timedelta = timedelta(minutes=15),
                 detection_policy: DetectionPolicy = DetectionPolicy(),
                 max_source_bytes: int = MAX_SOURCE_BYTES,
                 max_profile_attributes: int = DEFAULT_MAX_PROFILE_ATTRIBUTES,
                 owner_provisioning: bool = False,
                 retention_limits: RetentionLimits = RetentionLimits()) -> None:
        if type(owner_provisioning) is not bool:
            raise ValueError("Owner provisioning must be explicitly enabled.")
        if owner_provisioning and (type(repository) is not InMemoryArtifactRepository
                                   or type(identities) is not InMemoryIdentityProvider
                                   or type(policy) is not InMemoryAccessPolicy):
            raise ValueError("Owner provisioning is restricted to the supported volatile runtime.")
        self._authority = AuthorizationService(
            repository=repository, identities=identities, policy=policy,
            source_readers=source_readers, clock=clock, grant_ttl=grant_ttl,
            retention_limits=retention_limits)
        self._datasets = DatasetService(
            repository=repository, authority=self._authority,
            source_readers=source_readers, max_source_bytes=max_source_bytes,
            max_profile_attributes=max_profile_attributes,
            owner_policy=policy if owner_provisioning else None)
        self._mappings = MappingService(
            repository=repository, authority=self._authority,
            source_readers=source_readers)
        self._analysis = DeterministicAnalysisService(
            repository=repository, authority=self._authority,
            source_readers=source_readers, clock=clock, policy=detection_policy)
        self._queries = ResultQueryService(
            repository=repository, authority=self._authority)

    def register_dataset(self, command: RegisterDatasetCommand, *, context: ActorContext) -> DatasetProfileView:
        return self._datasets.register_dataset(command, context=context)

    def get_dataset_profile(self, dataset: DatasetIdentity, *, context: ActorContext) -> DatasetProfileView:
        return self._datasets.get_dataset_profile(dataset, context=context)

    def submit_mapping(self, command: SubmitMappingCommand, *, context: ActorContext) -> MappingDraftRef:
        return self._mappings.submit_mapping(command, context=context)

    def propose_mapping(self, dataset_id: str, mapping_document_ref: str, *, context: ActorContext) -> MappingProposalView:
        return self._mappings.propose_mapping(dataset_id, mapping_document_ref, context=context)

    def get_mapping_document(self, dataset_id: str, mapping_document_ref: str, *, context: ActorContext) -> MappingProposalView:
        return self._mappings.get_mapping_document(dataset_id, mapping_document_ref, context=context)

    def confirm_mapping(self, revision: MappingRevisionIdentity, *, context: ActorContext) -> MappingConfirmationView:
        return self._mappings.confirm_mapping(revision, context=context)

    def request_ingestion_authorization(self, command: AuthorizeIngestionCommand, *, context: ActorContext) -> IngestionAuthorizationView:
        return self._mappings.request_ingestion_authorization(command, context=context)

    def create_analysis(self, command: CreateAnalysisCommand, *, context: ActorContext) -> AnalysisReportView:
        return self._analysis.create_analysis(command, context=context)

    def get_analysis(self, analysis: AnalysisRef, *, context: ActorContext) -> AnalysisMetadata:
        return self._queries.get_analysis(analysis, context=context)

    def get_bottlenecks(self, analysis: AnalysisRef, *, context: ActorContext) -> BottleneckView:
        return self._queries.get_bottlenecks(analysis, context=context)

    def get_kpis(self, analysis: AnalysisRef, *, context: ActorContext) -> KPIView:
        return self._queries.get_kpis(analysis, context=context)

    def get_frequency_dfg(self, analysis: AnalysisRef, *, context: ActorContext) -> FrequencyDFGView:
        return self._queries.get_frequency_dfg(analysis, context=context)

    def get_analysis_report(self, analysis: AnalysisRef, *, context: ActorContext) -> AnalysisReportView:
        return self._queries.get_analysis_report(analysis, context=context)

    def get_evidence(self, analysis: AnalysisRef, evidence_id: str, *, context: ActorContext) -> EvidenceDescriptor:
        return self._queries.get_evidence(analysis, evidence_id, context=context)

    def get_activity_performance(self, analysis: AnalysisRef, *, context: ActorContext) -> ActivityPerformanceView:
        return self._queries.get_activity_performance(analysis, context=context)


    def list_cases(self, analysis: AnalysisRef, *, context: ActorContext,
                   page: PageWindow = PageWindow()) -> CaseListView:
        return self._queries.list_cases(analysis, context=context, page=page)

    def get_case_detail(self, analysis: AnalysisRef, case_id: str, *,
                        context: ActorContext, event_page: PageWindow = PageWindow(),
                        interval_page: PageWindow = PageWindow()) -> CaseDetailView:
        return self._queries.get_case_detail(analysis, case_id, context=context,
            event_page=event_page, interval_page=interval_page)


class ConfiguredRegistration:
    """Narrow server-side adapter for G-01; no administrative privileges.

    The transport must resolve ActorContext independently and validate settings.
    Uses the same registration policy and storage as the standard service.
    """
    def __init__(self, datasets: DatasetService) -> None:
        self._datasets = datasets

    def register_with_settings(self, command: RegisterDatasetCommand, *,
                               context: ActorContext,
                               csv_settings: CsvParsingSettings | None = None) -> DatasetProfileView:
        return self._datasets.register_with_settings(command, context=context,
                                                     csv_settings=csv_settings)


class RuntimeAdministration:
    """Trusted composition/administration capability, never an HTTP or AI tool.

    Possession of this object is privileged. These operations are NOT protected
    by caller-supplied ActorContext: keep the object outside request handlers.
    A future authenticated administrative boundary is a separate design task.
    """
    def __init__(self, *, identities: InMemoryIdentityProvider,
                 policy: InMemoryAccessPolicy, repository: InMemoryArtifactRepository,
                 authority: AuthorizationService) -> None:
        self._identities, self._policy = identities, policy
        self._repository, self._authority = repository, authority

    def provision_session(self, session: Session) -> None:
        self._identities.provision(session)

    def revoke_session(self, authentication_ref: str) -> None:
        self._identities.revoke(authentication_ref)

    def allow(self, actor_ref: str, actor_kind: str, action: Action,
              dataset: DatasetIdentity | None) -> None:
        if dataset is not None:
            require_same_dataset(dataset, self._repository.resolve_dataset_identity(dataset.dataset_id))
        if actor_kind != "human" and action in (Action.CONFIRM_MAPPING, Action.AUTHORIZE_INGESTION):
            raise ValueError("Human-only permission cannot be delegated to a nonhuman principal.")
        self._policy.allow(actor_ref, actor_kind, action, dataset)

    def deny(self, actor_ref: str, actor_kind: str, action: Action,
             dataset: DatasetIdentity | None) -> None:
        self._policy.deny(actor_ref, actor_kind, action, dataset)

    def revoke_approval(self, approval_ref: str) -> None:
        self._authority.revoke_approval(approval_ref)

    def revoke_grant(self, grant_ref: str) -> None:
        self._authority.revoke_grant(grant_ref)


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoRuntime:
    service: DashboardAnalysisService
    configured_registration: ConfiguredRegistration
    administration: RuntimeAdministration


def create_demo_runtime(*, source_readers: SourceReaderRegistry,
                        owner_provisioning: bool = False,
                        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                        grant_ttl: timedelta = timedelta(minutes=15),
                        detection_policy: DetectionPolicy = DetectionPolicy(),
                        max_source_bytes: int = MAX_SOURCE_BYTES,
                        max_profile_attributes: int = DEFAULT_MAX_PROFILE_ATTRIBUTES,
                        retention_limits: RetentionLimits = RetentionLimits()) -> DemoRuntime:
    """Create a fresh single-process runtime, without identities or permissions.

    Instantiate once at trusted server startup. Retain the administrative
    capability in trusted code; inject only the service and, if needed, narrow
    configured registration adapter into transport handlers.
    """
    repository = InMemoryArtifactRepository(retention_limits=retention_limits)
    identities = InMemoryIdentityProvider(retention_limits=retention_limits)
    policy = InMemoryAccessPolicy(retention_limits=retention_limits)
    service = ApplicationService(repository=repository, identities=identities,
        policy=policy, source_readers=source_readers, clock=clock,
        grant_ttl=grant_ttl, detection_policy=detection_policy,
        max_source_bytes=max_source_bytes, max_profile_attributes=max_profile_attributes,
        owner_provisioning=owner_provisioning, retention_limits=retention_limits)
    return DemoRuntime(service=service, configured_registration=ConfiguredRegistration(service._datasets),
        administration=RuntimeAdministration(identities=identities, policy=policy,
            repository=repository, authority=service._authority))
