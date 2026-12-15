"""Adversarial checks on dashboard projections of committed results.

Rehashed artifacts are injected only into the trusted test repository; this
is not an exposed mutation API or a claim of cryptographic authenticity.
"""
from dataclasses import replace
from datetime import timedelta
import json

import pytest
from application import result_query_service as queries
from application.analysis_service import json_bytes
from application.application_service_protocol import AnalysisRef, ApplicationErrorCode as Code
from application.authorization import Action, Session
from application.repository import ArtifactBlob
from core.models.capabilities import Capability
from core.models.mining_result import MiningResult
from core.services import mining_service
from core.mining.pm4py_adapter import MiningExecutionError
from pydantic import ValidationError
from test_application_activity_performance import committed
from test_application_dataset import fail, NOW


def replace_mining(env, snap, transform, *, valid=True):
    blob = next(b for b in snap.artifacts if b.role == 'mining_result')
    data = json.loads(blob.content)
    transform(data)
    content = json_bytes(data)
    # The altered artifact must be model-valid and checksummed. This ensures
    # the test exercises semantic cross-artifact checks, not malformed JSON.
    if valid:
        MiningResult.model_validate_json(content)
    else:
        with pytest.raises(ValidationError):
            MiningResult.model_validate_json(content)
    replacement = ArtifactBlob.from_bytes(role=blob.role, artifact_ref=blob.artifact_ref, content=content)
    changed = replace(snap, artifacts=tuple(replacement if b.role == blob.role else b for b in snap.artifacts))
    env.repo._analyses[snap.ref.analysis_id] = changed
    if valid:
        queries._restore(env.repo.get_analysis(AnalysisRef(analysis_id=snap.ref.analysis_id)))


def result_for(data, metric):
    return next(o['result'] for o in data['outcomes'] if o['assessment']['capability'] == metric.value)


@pytest.mark.parametrize('mutation', ['instance','missing-inline-endpoint'])
def test_rehashed_occurrence_binding(mutation, monkeypatch):
    if mutation == 'missing-inline-endpoint':
        def broken(*a, **k):
            raise MiningExecutionError('synthetic fault')
        monkeypatch.setattr(mining_service,'OCCURRENCE_ALGORITHMS',{
            **mining_service.OCCURRENCE_ALGORITHMS,Capability.QUEUE_WAITING_TIME:broken})
    env,svc,_,_,ref,snap,_ = committed('P2')
    def change(data):
        for metric in (Capability.PROCESSING_DURATION,Capability.QUEUE_WAITING_TIME):
            result = result_for(data,metric)
            if result is None:
                continue
            occurrence = result['activities'][0]['evidence'][0]['occurrence']
            if mutation == 'instance':
                occurrence['activity_instance_id'] = 'SYNTHETIC_SECRET_INVALID_ID'
            else:
                occurrence['queue_entry'] = {'status':'missing','observations':[]}
    replace_mining(env,snap,change)
    err = fail(Code.ARTIFACT_INTEGRITY_ERROR, svc.get_case_detail,ref,'P000000',context=env.ctx)
    assert 'SYNTHETIC_SECRET' not in str(err)


def test_rehashed_lifecycle_role_swap():
    def alter(rows):
        # Equal queue/start timestamps preserve numeric waiting duration even
        # if the stored primary observation references are reversed.
        rows[0]['timestamp'] = rows[1]['timestamp']
    env,svc,_,_,ref,snap,_ = committed('P3', alter=alter)
    def change(data):
        for metric in (Capability.PROCESSING_DURATION,Capability.QUEUE_WAITING_TIME):
            row = next(r for r in result_for(data,metric)['activities'] if r['activity']=='Cutting')
            occ = next(i['occurrence'] for i in row['evidence'] if i['occurrence']['source_event_indices']==[0,1,2])
            occ['queue_entry'],occ['start'] = occ['start'],occ['queue_entry']
    replace_mining(env,snap,change)
    fail(Code.ARTIFACT_INTEGRITY_ERROR,svc.get_case_detail,ref,'P000001',context=env.ctx)


def test_rehashed_case_span_binding():
    env,svc,_,_,ref,snap,_ = committed('P2')
    def change(data):
        a,b = result_for(data,Capability.OBSERVED_CASE_SPAN)['spans']
        a['case_id'],b['case_id'] = b['case_id'],a['case_id']
    replace_mining(env,snap,change,valid=False)
    fail(Code.ARTIFACT_INTEGRITY_ERROR,svc.list_cases,ref,context=env.ctx)
    fail(Code.ARTIFACT_INTEGRITY_ERROR,svc.get_case_detail,ref,'P000000',context=env.ctx)


@pytest.mark.parametrize('kind',['human','service','agent'])
def test_trusted_actor_policy(kind):
    env,svc,p,_,ref,_,_ = committed()
    ctx = replace(env.ctx,actor_ref='reader',actor_kind=kind,authentication_ref='reader-session')
    env.ids.provision(Session(actor_ref=ctx.actor_ref,actor_kind=kind,authentication_ref=ctx.authentication_ref,expires_at=NOW+timedelta(hours=1)))
    env.policy.allow(ctx.actor_ref,kind,Action.READ_ANALYSIS,p.identity)
    assert svc.get_activity_performance(ref,context=ctx).processing.activities
    fail(Code.AUTHORIZATION_DENIED,svc.list_cases,ref,context=ctx)
    env.policy.allow(ctx.actor_ref,kind,Action.READ_EVIDENCE,p.identity)
    if kind=='agent':
        fail(Code.AUTHORIZATION_DENIED,svc.list_cases,ref,context=ctx)
        fail(Code.AUTHORIZATION_DENIED,svc.get_case_detail,ref,'P000000',context=ctx)
    else:
        assert svc.list_cases(ref,context=ctx).cases
        assert svc.get_case_detail(ref,'P000000',context=ctx).events


def test_actor_kind_spoofing(monkeypatch):
    env,svc,_,_,ref,_,_ = committed()
    monkeypatch.setattr(queries,'_restore',lambda *a:pytest.fail('Untrusted identity reached restore'))
    fail(Code.AUTHENTICATION_REQUIRED,svc.list_cases,ref,context=replace(env.ctx,actor_kind='service'))


@pytest.mark.parametrize('operation',['activity','list','detail'])
def test_projection_error_cannot_bypass_final_acl(operation,monkeypatch):
    env,svc,p,_,ref,_,_ = committed()
    name,method,args = {
        'activity':('_activity_performance',svc.get_activity_performance,(ref,)),
        'list':('_case_list',svc.list_cases,(ref,)),
        'detail':('_case_detail',svc.get_case_detail,(ref,'P000000')),
    }[operation]
    def project(*a):
        env.policy.deny(env.ctx.actor_ref,env.ctx.actor_kind,Action.READ_ANALYSIS,p.identity)
        queries._fail(Code.ARTIFACT_INTEGRITY_ERROR,'Synthetic projection failure.')
    monkeypatch.setattr(queries,name,project)
    fail(Code.ANALYSIS_NOT_FOUND,method,*args,context=env.ctx)


@pytest.mark.parametrize('operation',['list','detail'])
def test_final_session_revocation(operation,monkeypatch):
    env,svc,_,_,ref,_,_ = committed()
    name,method,args = ('_case_list',svc.list_cases,(ref,)) if operation=='list' else ('_case_detail',svc.get_case_detail,(ref,'P000000'))
    original=getattr(queries,name)
    def project(*a):
        view=original(*a)
        env.ids.revoke(env.ctx.authentication_ref)
        return view
    monkeypatch.setattr(queries,name,project)
    fail(Code.AUTHENTICATION_REQUIRED,method,*args,context=env.ctx)


def test_detail_mutation_cannot_change_snapshot():
    env,svc,_,_,ref,snap,_ = committed('P3')
    d=svc.get_case_detail(ref,'P000000',context=env.ctx)
    object.__setattr__(d.events[0],'activity','MUTATED')
    object.__setattr__(d.intervals[0],'duration_microseconds',999)
    second=svc.get_case_detail(ref,'P000000',context=env.ctx)
    assert second.events[0].activity!='MUTATED' and second.intervals[0].duration_microseconds!=999
    assert env.repo.get_analysis(ref)==snap
