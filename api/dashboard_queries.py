"""Read-only HTTP adapters for WP-M2-07.11f; use the existing trusted runtime."""
from typing import Annotated
from fastapi import APIRouter, Query
from api.main import APIError
from api.schemas import ErrorResponse
from api.experimental_workflow import Access, call
from application.application_service_protocol import AnalysisRef, ApplicationError
from application.dashboard_query_protocol import PageWindow
from api.dashboard_responses import ActivityPerformanceResponse, CaseListResponse, CaseDetailResponse

router = APIRouter(prefix='/experimental/v1', tags=['Dashboard queries — experimental'],
    responses={s: {'model': ErrorResponse} for s in (401,403,404,409,422,500,501)})
Revision = Annotated[str, Query(min_length=1, max_length=128)]
Offset = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=200)]
CaseID = Annotated[str, Query(min_length=1)]


def query(access, operation, analysis_id, result_revision, response_type, *args, **kwargs):
    service, context = access
    method = getattr(service, operation, None)
    if not callable(method):
        raise APIError(501, 'SERVICE_NOT_IMPLEMENTED', 'Dashboard query service not configured.')
    def invoke():
        try:
            return method(AnalysisRef(analysis_id=analysis_id, result_revision=result_revision),
                          *args, context=context, **kwargs)
        except ApplicationError as exc:
            diagnostics = {d.diagnostic_code for d in exc.details}
            if exc.code.value == 'EVIDENCE_NOT_FOUND' and 'CASE_NOT_FOUND' in diagnostics:
                raise APIError(404, 'CASE_NOT_FOUND', 'Case not found in result revision.') from None
            if exc.code.value == 'PUBLIC_PROJECTION_UNSUPPORTED' and 'INVALID_QUERY' in diagnostics:
                raise APIError(422, 'INVALID_QUERY', 'Invalid dashboard query.') from None
            raise
    value = call(invoke)
    projected = response_type.model_validate(value)
    if (projected.scope.result.analysis_id, projected.scope.result.result_revision) != (analysis_id, result_revision):
        raise APIError(409, 'RESULT_REVISION_MISMATCH', 'Analysis revision differs.')
    return projected

@router.get('/analyses/{analysis_id}/activity-performance', response_model=ActivityPerformanceResponse)
def activity_performance(analysis_id: str, result_revision: Revision, access: Access):
    return query(access, 'get_activity_performance', analysis_id, result_revision, ActivityPerformanceResponse)

@router.get('/analyses/{analysis_id}/cases', response_model=CaseListResponse)
def list_cases(analysis_id: str, result_revision: Revision, access: Access, offset: Offset=0, limit: Limit=100):
    return query(access, 'list_cases', analysis_id, result_revision, CaseListResponse, page=PageWindow(offset=offset, limit=limit))

@router.get('/analyses/{analysis_id}/cases/detail', response_model=CaseDetailResponse)
def case_detail(analysis_id: str, result_revision: Revision, case_id: CaseID, access: Access,
                event_offset: Offset=0, event_limit: Limit=100, interval_offset: Offset=0, interval_limit: Limit=100):
    return query(access, 'get_case_detail', analysis_id, result_revision, CaseDetailResponse, case_id,
        event_page=PageWindow(offset=event_offset, limit=event_limit),
        interval_page=PageWindow(offset=interval_offset, limit=interval_limit))
