"""Integration through the candidate application port; real PM4Py in Docker."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from inspect import signature

import pytest
from application.application_service import ApplicationService
from application.application_service_protocol import (
    AnalysisService, AnalysisRef, ApplicationErrorCode as Code,
    AuthorizeIngestionCommand, CreateAnalysisCommand, SubmitMappingCommand,
)
from application.authorization import Action
from application import analysis_service
from core.models.common import SourceFormat
from test_application_dataset import Env, NOW, cmd, fail
from test_application_mapping import SOURCE, XES, mapping

METHODS = tuple(n for n, v in vars(AnalysisService).items()
                if not n.startswith('_') and callable(v))


def runtime():
    env = Env()
    svc = ApplicationService(repository=env.repo, identities=env.ids,
        policy=env.policy, source_readers=env.readers, clock=lambda: NOW)
    return env, svc


def register(env, svc, source=SOURCE, fmt=SourceFormat.CSV):
    p = svc.register_dataset(cmd(source, fmt), context=env.ctx)
    for a in Action:
        if a != Action.REGISTER_DATASET:
            env.policy.allow(env.ctx.actor_ref, env.ctx.actor_kind, a, p.identity)
    return p


def prepare(env, svc, source=SOURCE, fmt=SourceFormat.CSV):
    p = register(env, svc, source, fmt)
    assert svc.get_dataset_profile(p.identity, context=env.ctx) == p
    d = svc.submit_mapping(SubmitMappingCommand(dataset=p.identity, mapping=mapping(p)), context=env.ctx)
    v = svc.propose_mapping(p.identity.dataset_id, d.mapping_document_ref, context=env.ctx)
    assert v.draft == d and v.diagnostics.is_valid
    assert svc.get_mapping_document(p.identity.dataset_id, d.mapping_document_ref, context=env.ctx) == v
    a = svc.confirm_mapping(d.revision, context=env.ctx)
    g = svc.request_ingestion_authorization(AuthorizeIngestionCommand(revision=d.revision,
        approval_ref=a.approval_ref), context=env.ctx)
    return p, d, CreateAnalysisCommand(revision=d.revision, approval_ref=a.approval_ref,
        ingestion_authorization_ref=g.ingestion_authorization_ref)


def ref(r):
    return AnalysisRef(analysis_id=r.metadata.ref.analysis_id, result_revision=r.metadata.ref.result_revision)


@pytest.mark.parametrize('method', METHODS)
def test_signature(method):
    assert signature(getattr(ApplicationService, method)) == signature(getattr(AnalysisService, method))


def test_exact_public_surface():
    assert len(METHODS) == 14
    assert {n for n, v in vars(ApplicationService).items() if not n.startswith('_') and callable(v)} == set(METHODS) | {"get_activity_performance", "list_cases", "get_case_detail"}


@pytest.mark.parametrize('source,fmt,counts', [(SOURCE, SourceFormat.CSV, (2,1)), (XES, SourceFormat.XES, (1,1))])
def test_complete_workflow(source, fmt, counts, monkeypatch):
    env, svc = runtime()
    p,d,c = prepare(env,svc,source,fmt)
    r = svc.create_analysis(c, context=env.ctx)
    assert (r.metadata.event_count,r.metadata.case_count) == counts
    assert r.metadata.execution_status == 'completed'
    def forbidden(*args, **kwargs):
        pytest.fail('A query reexecuted an analytical operation')
    monkeypatch.setattr(analysis_service,'run_mining',forbidden)
    monkeypatch.setattr(analysis_service,'run_detection',forbidden)
    monkeypatch.setattr(analysis_service.IngestionService,'ingest',forbidden)
    f = ref(r)
    assert svc.get_analysis(f,context=env.ctx)==r.metadata
    assert svc.get_analysis_report(f,context=env.ctx)==r
    b=svc.get_bottlenecks(f,context=env.ctx)
    assert (b.detection,b.bindings)==(r.detection,r.candidate_bindings)
    assert svc.get_kpis(f,context=env.ctx).metrics==r.metrics
    graph=svc.get_frequency_dfg(f,context=env.ctx)
    assert graph.dfg is not None and len(graph.dfg.transitions)==(1 if fmt==SourceFormat.CSV else 0)
    for e in r.evidence:
        assert svc.get_evidence(f,e.evidence_id,context=env.ctx)==e


def test_no_implicit_dataset_permission():
    env,svc=runtime(); p=svc.register_dataset(cmd(SOURCE),context=env.ctx)
    fail(Code.AUTHORIZATION_DENIED,svc.get_dataset_profile,p.identity,context=env.ctx)
    fail(Code.AUTHORIZATION_DENIED,svc.submit_mapping,SubmitMappingCommand(dataset=p.identity,mapping=mapping(p)),context=env.ctx)


def test_cross_principal_workflow():
    env,svc=runtime(); p,d,c=prepare(env,svc)
    fail(Code.MAPPING_DOCUMENT_NOT_FOUND,svc.get_mapping_document,p.identity.dataset_id,d.mapping_document_ref,context=env.other)
    fail(Code.AUTHORIZATION_DENIED,svc.create_analysis,c,context=env.other)
    r=svc.create_analysis(c,context=env.ctx)
    fail(Code.ANALYSIS_NOT_FOUND,svc.get_analysis_report,ref(r),context=env.other)


def test_no_forged_grant():
    env,svc=runtime(); _,_,c=prepare(env,svc)
    fail(Code.INGESTION_NOT_AUTHORIZED,svc.create_analysis,replace(c,ingestion_authorization_ref='invented'),context=env.ctx)


def test_session_revocation():
    env,svc=runtime(); _,_,c=prepare(env,svc)
    r=svc.create_analysis(c,context=env.ctx)
    env.ids.revoke(env.ctx.authentication_ref)
    fail(Code.AUTHENTICATION_REQUIRED,svc.create_analysis,c,context=env.ctx)
    fail(Code.AUTHENTICATION_REQUIRED,svc.get_analysis_report,ref(r),context=env.ctx)


def test_independent_results_and_evidence():
    env,svc=runtime(); _,_,c=prepare(env,svc)
    r=svc.create_analysis(c,context=env.ctx); q=svc.create_analysis(c,context=env.ctx)
    assert ref(r)!=ref(q)
    assert svc.get_analysis_report(ref(r),context=env.ctx)==r
    fail(Code.EVIDENCE_NOT_FOUND,svc.get_evidence,ref(r),q.evidence[0].evidence_id,context=env.ctx)


def test_concurrent_runs():
    env,svc=runtime(); _,_,c=prepare(env,svc)
    with ThreadPoolExecutor(max_workers=4) as pool:
        reports=list(pool.map(lambda _:svc.create_analysis(c,context=env.ctx),range(4)))
    assert len({r.metadata.ref.analysis_id for r in reports})==4
    for r in reports:
        assert svc.get_analysis_report(ref(r),context=env.ctx)==r


def test_same_bytes_distinct_datasets():
    env,svc=runtime(); p,d,c=prepare(env,svc)
    q=svc.register_dataset(cmd(SOURCE),context=env.ctx)
    assert p.identity.input_sha256==q.identity.input_sha256 and p.identity!=q.identity
    fail(Code.AUTHORIZATION_DENIED,svc.get_dataset_profile,q.identity,context=env.ctx)
    fail(Code.MAPPING_DOCUMENT_NOT_FOUND,svc.get_mapping_document,q.identity.dataset_id,d.mapping_document_ref,context=env.ctx)


def test_registration_limit():
    env=Env(); svc=ApplicationService(repository=env.repo,identities=env.ids,policy=env.policy,
        source_readers=env.readers,clock=lambda:NOW,max_source_bytes=2)
    fail(Code.FILE_TOO_LARGE,svc.register_dataset,cmd(SOURCE),context=env.ctx)
