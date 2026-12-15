"""Local integration candidate; not the approved public REST contract."""
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException
from api.main import (APIError, api_error_handler, request_validation_handler,
                      unexpected_error_handler, http_error_handler, upload_dataset)
from api.dependencies import get_analysis_service, get_trusted_context
from api.schemas import DatasetProfile, ErrorResponse
from application.application_service_protocol import (
    ActorContext, AnalysisService, ApplicationError, AnalysisRef, DatasetIdentity,
    SubmitMappingCommand, MappingRevisionIdentity, AuthorizeIngestionCommand,
    CreateAnalysisCommand,
)
from core.models.mapping import EventLogMapping
from core.models.validation import ValidationResult
from core.models.detection_result import DetectionResult
from core.models.mining import FrequencyDFG
from core.models.capabilities import CapabilityReport

class DTO(BaseModel):
    model_config = ConfigDict(extra='forbid')

class Identity(DTO):
    dataset_id: str = Field(min_length=1)
    input_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    def internal(self):
        return DatasetIdentity(dataset_id=self.dataset_id, input_sha256=self.input_sha256)

class Revision(Identity):
    mapping_id: str = Field(min_length=1)
    mapping_version: int = Field(ge=1)
    mapping_contract_version: Literal['0.1.0']
    def internal_revision(self):
        return MappingRevisionIdentity(dataset=self.internal(), mapping_id=self.mapping_id,
            mapping_version=self.mapping_version, mapping_contract_version=self.mapping_contract_version)

def revision_view(r):
    return Revision(dataset_id=r.dataset.dataset_id, input_sha256=r.dataset.input_sha256,
        mapping_id=r.mapping_id, mapping_version=r.mapping_version,
        mapping_contract_version=r.mapping_contract_version)

class Submit(DTO):
    dataset: Identity
    mapping: EventLogMapping

class Review(DTO):
    revision: Revision
    mapping_document_ref: str
    fingerprint_version: str
    revision_fingerprint: str
    mapping: dict
    diagnostics: ValidationResult
    status: Literal['proposed'] = 'proposed'

class Confirm(DTO):
    revision: Revision
    mapping_document_ref: str
    revision_fingerprint: str
    confirmed: Literal[True]

class Confirmation(DTO):
    revision: Revision
    approval_ref: str
    revision_fingerprint: str
    actor_ref: str
    confirmed_at: str

class Authorize(DTO):
    revision: Revision
    approval_ref: str
    authorized: Literal[True]

class Grant(DTO):
    revision: Revision
    approval_ref: str
    ingestion_authorization_ref: str
    revision_fingerprint: str

class Execute(DTO):
    revision: Revision
    approval_ref: str
    ingestion_authorization_ref: str

class Outcome(DTO):
    capability: str
    execution_status: str
    failure_code: str | None

class Limit(DTO):
    code: str
    description: str
    affected_capabilities: tuple[str, ...]

class Summary(DTO):
    analysis_id: str
    result_revision: str
    revision: Revision
    execution_status: Literal['completed', 'completed_with_failures']
    event_count: int
    case_count: int
    outcomes: list[Outcome]
    limitations: list[Limit]
    canonical_log_sha256: str
    mapping_revision_fingerprint: str
    original_capabilities: CapabilityReport
    execution_capabilities: CapabilityReport

class Evidence(DTO):
    evidence_id: str
    artifact_ref: str
    description: str

class Binding(DTO):
    evidence_category: str
    target_identity: tuple[str, ...]
    candidate_id: str
    ranking_group_id: str | None
    evidence_ids: tuple[str, ...]

class DetectionResponse(DTO):
    analysis_id: str
    result_revision: str
    detection: DetectionResult
    bindings: list[Binding]
    evidence: list[Evidence]

class GraphResponse(DTO):
    analysis_id: str
    result_revision: str
    execution_status: str
    failure_code: str | None
    unavailable_reason: str | None
    dfg: FrequencyDFG | None
    evidence: list[Evidence]

# Experimental mapping; mask internal/provider failures, preserve service not-found semantics.
CODES = {
    'AUTHENTICATION_REQUIRED':401, 'AUTHORIZATION_DENIED':403,
    'DATASET_NOT_FOUND':404, 'MAPPING_DOCUMENT_NOT_FOUND':404,
    'MAPPING_REVISION_NOT_FOUND':404, 'ANALYSIS_NOT_FOUND':404,
    'EVIDENCE_NOT_FOUND':404, 'DATASET_ID_MISMATCH':409,
    'MAPPING_REVISION_MISMATCH':409, 'MAPPING_NOT_CONFIRMED':409,
    'APPROVAL_INVALID':409, 'INGESTION_NOT_AUTHORIZED':403,
    'RESULT_REVISION_MISMATCH':409, 'ANALYSIS_NOT_READY':409,
    'INVALID_MAPPING':422, 'INVALID_SOURCE':422, 'SOURCE_PROFILE_INVALID':422,
    'FILE_TOO_LARGE':413, 'EMPTY_FILE':422, 'UNSUPPORTED_LOG_FORMAT':415,
    'SERVICE_NOT_IMPLEMENTED':501,
}

def call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except ApplicationError as exc:
        status = CODES.get(exc.code.value, 500)
        if status == 500:
            raise APIError(500, 'INTERNAL_ERROR', 'Application operation failed.') from exc
        raise APIError(status, exc.code.value, 'Application operation rejected.') from exc

def require(service: Annotated[AnalysisService | None, Depends(get_analysis_service)],
            context: Annotated[ActorContext | None, Depends(get_trusted_context)]):
    if service is None:
        raise APIError(501, 'SERVICE_NOT_IMPLEMENTED', 'Service not configured.')
    if context is None:
        raise APIError(401, 'AUTHENTICATION_REQUIRED', 'Trusted actor context required.')
    return service, context

Access = Annotated[tuple, Depends(require)]
router = APIRouter(prefix='/experimental/v1', tags=['Experimental workflow'],
    responses={s:{'model':ErrorResponse} for s in (401,403,404,409,422,500,501)})

@router.post('/datasets/{dataset_id}/mapping/documents', response_model=Review)
def submit(dataset_id: str, body: Submit, access: Access):
    svc, ctx = access
    if dataset_id != body.dataset.dataset_id:
        raise APIError(409, 'DATASET_ID_MISMATCH', 'Dataset identifiers differ.')
    draft = call(svc.submit_mapping, SubmitMappingCommand(dataset=body.dataset.internal(),
        mapping=body.mapping), context=ctx)
    view = call(svc.propose_mapping, dataset_id, draft.mapping_document_ref, context=ctx)
    return Review(revision=revision_view(view.draft.revision), mapping_document_ref=view.draft.mapping_document_ref,
        fingerprint_version=view.draft.fingerprint_version, revision_fingerprint=view.draft.revision_fingerprint,
        mapping=view.mapping.to_contract_dict(), diagnostics=view.diagnostics)

@router.post('/datasets/{dataset_id}/mapping/confirm', response_model=Confirmation)
def confirm(dataset_id: str, body: Confirm, access: Access):
    svc, ctx = access
    rev = body.revision.internal_revision()
    if dataset_id != rev.dataset.dataset_id:
        raise APIError(409, 'DATASET_ID_MISMATCH', 'Dataset identifiers differ.')
    reviewed = call(svc.get_mapping_document, dataset_id, body.mapping_document_ref, context=ctx)
    if reviewed.draft.revision != rev or reviewed.draft.revision_fingerprint != body.revision_fingerprint:
        raise APIError(409, 'MAPPING_REVISION_MISMATCH', 'Review the exact mapping revision.')
    result = call(svc.confirm_mapping, rev, context=ctx)
    return Confirmation(revision=revision_view(result.draft.revision), approval_ref=result.approval_ref,
        revision_fingerprint=result.draft.revision_fingerprint, actor_ref=result.actor_ref,
        confirmed_at=result.confirmed_at.isoformat())

@router.post('/datasets/{dataset_id}/ingestion-authorizations', response_model=Grant)
def authorize(dataset_id: str, body: Authorize, access: Access):
    svc, ctx = access
    rev = body.revision.internal_revision()
    if dataset_id != rev.dataset.dataset_id:
        raise APIError(409, 'DATASET_ID_MISMATCH', 'Dataset identifiers differ.')
    result = call(svc.request_ingestion_authorization, AuthorizeIngestionCommand(revision=rev,
        approval_ref=body.approval_ref), context=ctx)
    return Grant(revision=revision_view(result.revision), approval_ref=result.approval_ref,
        ingestion_authorization_ref=result.ingestion_authorization_ref, revision_fingerprint=result.revision_fingerprint)

@router.post('/analyses', response_model=Summary)
def execute(body: Execute, access: Access):
    svc, ctx = access
    r = call(svc.create_analysis, CreateAnalysisCommand(revision=body.revision.internal_revision(),
        approval_ref=body.approval_ref, ingestion_authorization_ref=body.ingestion_authorization_ref), context=ctx)
    m = r.metadata
    return Summary(analysis_id=m.ref.analysis_id, result_revision=m.ref.result_revision,
        revision=revision_view(m.source.confirmed_mapping.draft.revision), execution_status=m.execution_status,
        event_count=m.event_count, case_count=m.case_count,
        outcomes=[Outcome(capability=o.capability, execution_status=o.execution_status.value,
            failure_code=o.failure_code) for o in m.outcomes],
        limitations=[Limit(code=l.code, description=l.description, affected_capabilities=l.affected_capabilities) for l in m.limitations],
        canonical_log_sha256=m.artifacts.canonical_log_sha256,
        mapping_revision_fingerprint=m.artifacts.mapping_revision_fingerprint,
        original_capabilities=r.original_capabilities, execution_capabilities=r.execution_capabilities)

def evidence_view(items):
    return [Evidence(evidence_id=e.evidence_id, artifact_ref=e.artifact_ref, description=e.description) for e in items]

@router.get('/analyses/{analysis_id}/bottlenecks', response_model=DetectionResponse)
def bottlenecks(analysis_id: str, result_revision: str, access: Access):
    svc, ctx = access
    r = call(svc.get_bottlenecks, AnalysisRef(analysis_id=analysis_id,result_revision=result_revision),context=ctx)
    return DetectionResponse(analysis_id=r.metadata.ref.analysis_id, result_revision=r.metadata.ref.result_revision,
        detection=r.detection, bindings=[Binding(evidence_category=b.evidence_category,target_identity=b.target_identity,
            candidate_id=b.candidate_id,ranking_group_id=b.ranking_group_id,evidence_ids=b.evidence_ids) for b in r.bindings],
        evidence=evidence_view(r.evidence))

@router.get('/analyses/{analysis_id}/dfg', response_model=GraphResponse)
def dfg(analysis_id: str, result_revision: str, access: Access):
    svc, ctx = access
    r = call(svc.get_frequency_dfg, AnalysisRef(analysis_id=analysis_id,result_revision=result_revision),context=ctx)
    return GraphResponse(analysis_id=r.metadata.ref.analysis_id, result_revision=r.metadata.ref.result_revision,
        execution_status=r.execution_status.value, failure_code=r.failure_code, unavailable_reason=r.unavailable_reason,
        dfg=r.dfg, evidence=evidence_view(r.evidence))

# Separate application: existing M1 app and static OpenAPI stay unchanged.
def create_experimental_app(*, lifespan=None) -> FastAPI:
    """Create an independent workflow application; never mutate another server."""
    app = FastAPI(title='P05 — Experimental deterministic workflow', version='0.1.0-demo', lifespan=lifespan)
    app.add_exception_handler(APIError, api_error_handler)
    app.add_exception_handler(RequestValidationError, request_validation_handler)
    app.add_exception_handler(HTTPException, http_error_handler)
    app.add_exception_handler(Exception, unexpected_error_handler)
    app.add_api_route('/api/v1/datasets/upload', upload_dataset, methods=['POST'], response_model=DatasetProfile,
        responses={s:{'model':ErrorResponse} for s in (401,403,413,415,422,500,501)})
    app.include_router(router)
    return app


app = create_experimental_app()
