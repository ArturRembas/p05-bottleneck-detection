"""WP-M2-07.11c: revision-bound case projection and privacy checks."""
from dataclasses import fields, replace
from datetime import timedelta
from inspect import signature

import pytest
from application import analysis_service, result_query_service as queries
from application.application_service import ApplicationService
from application.application_service_protocol import AnalysisRef, ApplicationErrorCode as Code
from application.authorization import Action, Session
from application.dashboard_query_protocol import DashboardAnalysisService, PageWindow
from core.models.capabilities import Capability
from core.models.event_log import CanonicalEventLog
from core.services import mining_service
from core.mining.pm4py_adapter import MiningExecutionError
from test_application_activity_performance import committed, METRICS
from test_application_dataset import fail, NOW


@pytest.mark.parametrize('profile', ['P1','P2','P3'])
@pytest.mark.parametrize('fmt', ['csv','xes'])
def test_exact_case_inventory(profile, fmt):
    env,svc,_,r,ref,snap,mining = committed(profile,fmt)
    log = CanonicalEventLog.model_validate_json(next(b.content for b in snap.artifacts if b.role=='canonical_log'))
    listing = svc.list_cases(ref,context=env.ctx)
    assert listing.scope.result == r.metadata.ref
    assert listing.scope.case_notion == log.metadata.case_notion
    assert listing.canonical_evidence_id == next(e.evidence_id for e in r.evidence if e.artifact_ref == r.metadata.artifacts.canonical_log_ref)
    ids = sorted({e.case_id for e in log.events})
    assert [c.case_id for c in listing.cases] == ids
    assert listing.page.total == len(ids)
    spans = {s.case_id:s for s in mining.outcome_for(Capability.OBSERVED_CASE_SPAN).result.spans}
    for c in listing.cases:
        events = [e for e in log.events if e.case_id==c.case_id]
        assert (c.event_count,c.first_timestamp,c.last_timestamp,c.observed_span_seconds)==(len(events),events[0].timestamp,events[-1].timestamp,spans[c.case_id].duration_seconds)
        d = svc.get_case_detail(ref,c.case_id,context=env.ctx)
        assert d.case == c and d.scope == listing.scope
        assert d.span_outcome == listing.span_outcome
        assert [(e.source_event_index,e.activity,e.timestamp,e.lifecycle) for e in d.events] == [(e.source_event_index,e.activity,e.timestamp,e.lifecycle) for e in events]
        assert {f.name for f in fields(d.events[0])} == {'source_event_index','activity','timestamp','lifecycle'}
        expected = []
        for metric in METRICS:
            o = mining.outcome_for(metric)
            if o.result is not None:
                for row in sorted(o.result.activities,key=lambda a:a.activity):
                    for i in sorted(row.evidence,key=lambda e:e.occurrence.source_event_indices):
                        occ=i.occurrence
                        if occ.case_id==c.case_id:
                            start,end = (occ.start.instant,occ.completion.instant) if metric==METRICS[0] else (occ.queue_entry.instant,occ.start.instant)
                            expected.append((metric,occ.activity,occ.source_event_indices,start,end,i.duration_microseconds,i.duration_seconds))
        assert [(i.metric,i.activity,i.source_event_indices,i.start,i.end,i.duration_microseconds,i.duration_seconds) for i in d.intervals] == expected
        assert d.interval_page.total == len(expected)
        if profile=='P1': assert not d.intervals
        else: assert len(d.intervals)==20


def test_pagination():
    env,svc,_,_,ref,_,_=committed('P3')
    full=svc.list_cases(ref,context=env.ctx)
    a=svc.list_cases(AnalysisRef(analysis_id=ref.analysis_id),context=env.ctx,page=PageWindow(limit=1))
    b=svc.list_cases(ref,context=env.ctx,page=PageWindow(offset=a.page.next_offset,limit=1))
    assert a.cases+b.cases == full.cases and b.page.next_offset is None
    beyond=svc.list_cases(ref,context=env.ctx,page=PageWindow(offset=100))
    assert beyond.cases==() and beyond.page.total==2 and beyond.page.next_offset is None
    case=full.cases[0].case_id
    d=svc.get_case_detail(ref,case,context=env.ctx)
    e=svc.get_case_detail(ref,case,context=env.ctx,event_page=PageWindow(offset=2,limit=3),interval_page=PageWindow(offset=5,limit=2))
    assert e.events==d.events[2:5] and e.intervals==d.intervals[5:7]
    assert (e.event_page.next_offset,e.interval_page.next_offset)==(5,7)
    assert svc.get_case_detail(ref,case,context=env.ctx,event_page=PageWindow(offset=100),interval_page=PageWindow(offset=100)).events==()


@pytest.mark.parametrize('window',[PageWindow(offset=-1),PageWindow(offset=True),PageWindow(offset='1'),PageWindow(limit=0),PageWindow(limit=201),PageWindow(limit=False),PageWindow(limit=1.0),None])
def test_invalid_page(window):
    env,svc,_,_,ref,_,_=committed()
    err=fail(Code.PUBLIC_PROJECTION_UNSUPPORTED,svc.list_cases,ref,context=env.ctx,page=window)
    assert err.details[0].diagnostic_code=='INVALID_QUERY'
    for kw in ('event_page','interval_page'):
        err=fail(Code.PUBLIC_PROJECTION_UNSUPPORTED,svc.get_case_detail,ref,'P000000',context=env.ctx,**{kw:window})
        assert err.details[0].diagnostic_code=='INVALID_QUERY'


def test_exact_case_id_singleton_and_ties():
    def alter(rows):
        rows[0]['case_id']='Order/α?1'
        rows[2]['timestamp']=rows[1]['timestamp']
    env,svc,_,_,ref,_,_=committed('P1',alter=alter)
    d=svc.get_case_detail(ref,'Order/α?1',context=env.ctx)
    assert d.case.event_count==1 and d.case.observed_span_seconds==0
    for bad in ('order/α?1','Order/α?1 '):
        e=fail(Code.EVIDENCE_NOT_FOUND,svc.get_case_detail,ref,bad,context=env.ctx)
        assert e.details[0].diagnostic_code=='CASE_NOT_FOUND' and bad not in e.message
    for bad in ('', ' ', None, 1):
        e=fail(Code.PUBLIC_PROJECTION_UNSUPPORTED,svc.get_case_detail,ref,bad,context=env.ctx)
        assert e.details[0].diagnostic_code=='INVALID_QUERY'
    d=svc.get_case_detail(ref,'P000000',context=env.ctx)
    assert [(e.timestamp,e.source_event_index) for e in d.events]==sorted((e.timestamp,e.source_event_index) for e in d.events)


@pytest.mark.parametrize('metric',[Capability.OBSERVED_CASE_SPAN,*METRICS])
def test_failed_metric_preserves_independent_outcome(metric,monkeypatch):
    def broken(*a,**k): raise MiningExecutionError('SECRET')
    name='EVENT_ALGORITHMS' if metric==Capability.OBSERVED_CASE_SPAN else 'OCCURRENCE_ALGORITHMS'
    monkeypatch.setattr(mining_service,name,{**getattr(mining_service,name),metric:broken})
    env,svc,_,_,ref,_,_=committed()
    d=svc.get_case_detail(ref,'P000000',context=env.ctx)
    states={Capability.OBSERVED_CASE_SPAN:d.span_outcome,METRICS[0]:d.processing_outcome,METRICS[1]:d.waiting_outcome}
    assert states[metric].failure_code=='execution_error'
    assert 'SECRET' not in repr(d)
    if metric==Capability.OBSERVED_CASE_SPAN: assert d.case.observed_span_seconds is None
    else: assert not any(i.metric==metric for i in d.intervals)


@pytest.mark.parametrize('mode,code',[('no-evidence',Code.AUTHORIZATION_DENIED),('no-analysis',Code.ANALYSIS_NOT_FOUND),('agent',Code.AUTHORIZATION_DENIED),('other',Code.ANALYSIS_NOT_FOUND),('revoked',Code.AUTHENTICATION_REQUIRED),('wrong-revision',Code.RESULT_REVISION_MISMATCH)])
def test_case_authorization_before_restore(mode,code,monkeypatch):
    env,svc,p,_,ref,_,_=committed()
    ctx=env.ctx
    if mode=='no-evidence': env.policy.deny(ctx.actor_ref,ctx.actor_kind,Action.READ_EVIDENCE,p.identity)
    elif mode=='no-analysis': env.policy.deny(ctx.actor_ref,ctx.actor_kind,Action.READ_ANALYSIS,p.identity)
    elif mode=='agent':
        ctx=replace(ctx,actor_kind='agent',actor_ref='agent',authentication_ref='agent-session')
        env.ids.provision(Session(actor_kind='agent',actor_ref='agent',authentication_ref='agent-session',expires_at=NOW+timedelta(hours=1)))
        for action in (Action.READ_ANALYSIS,Action.READ_EVIDENCE):env.policy.allow(ctx.actor_ref,ctx.actor_kind,action,p.identity)
    elif mode=='other':ctx=env.other
    elif mode=='revoked':env.ids.revoke(ctx.authentication_ref)
    else:ref=replace(ref,result_revision='wrong')
    monkeypatch.setattr(queries,'_restore',lambda *a:pytest.fail('Unauthorized restore'))
    fail(code,svc.list_cases,ref,context=ctx)
    fail(code,svc.get_case_detail,ref,'P000000',context=ctx)


def test_no_reexecution_and_one_restore(monkeypatch):
    env,svc,_,r,ref,snap,_=committed()
    def forbidden(*a,**k):pytest.fail('Unexpected analytical or write operation')
    for obj,name in ((analysis_service,'run_mining'),(analysis_service,'run_detection'),(analysis_service.IngestionService,'ingest'),(env.readers,'read'),(env.repo,'commit_analysis')):monkeypatch.setattr(obj,name,forbidden)
    original=queries._restore; calls=[]
    def restore(s):calls.append(s.ref);return original(s)
    monkeypatch.setattr(queries,'_restore',restore)
    svc.list_cases(ref,context=env.ctx);svc.get_case_detail(ref,'P000000',context=env.ctx)
    assert calls==[snap.ref,snap.ref] and env.repo.get_analysis(ref)==snap
    assert svc.get_analysis_report(ref,context=env.ctx)==r


@pytest.mark.parametrize('missing',[False,True])
def test_final_revocation(missing,monkeypatch):
    env,svc,p,_,ref,_,_=committed()
    original=queries._case_detail
    def project(*a):
        try:return original(*a)
        finally:env.policy.deny(env.ctx.actor_ref,env.ctx.actor_kind,Action.READ_EVIDENCE,p.identity)
    monkeypatch.setattr(queries,'_case_detail',project)
    fail(Code.AUTHORIZATION_DENIED,svc.get_case_detail,ref,'missing' if missing else 'P000000',context=env.ctx)


def test_corrupted_artifact():
    env,svc,_,_,ref,snap,_=committed()
    env.repo._analyses[snap.ref.analysis_id]=replace(snap,artifacts=tuple(replace(b,content=b'corrupt') if b.role=='canonical_log' else b for b in snap.artifacts))
    fail(Code.ARTIFACT_INTEGRITY_ERROR,svc.list_cases,ref,context=env.ctx)
    fail(Code.ARTIFACT_INTEGRITY_ERROR,svc.get_case_detail,ref,'P000000',context=env.ctx)


def test_case_signatures():
    for name in ('list_cases','get_case_detail'):
        assert signature(getattr(ApplicationService,name),eval_str=True)==signature(getattr(DashboardAnalysisService,name))
