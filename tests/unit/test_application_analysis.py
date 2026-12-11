"""Orchestration tests: real services and original PM4Py adapter.

Run against the locked development image; no analytical mock on happy paths.
Fault injection tests deliberately alter trusted boundary responses.
"""
from dataclasses import replace
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from application import analysis_service as module
from application.analysis_service import DeterministicAnalysisService
from application.application_service_protocol import AnalysisRef, ApplicationErrorCode as Code, CreateAnalysisCommand
from application.authorization import Action
from core.models.common import SourceFormat
from core.models.detection_result import DetectionResult
from core.models.mining_result import MiningResult
from core.models.capabilities import Capability
from core.models.mapping_context import canonical_log_sha256
from core.models.event_log import CanonicalEventLog
from core.models.detection import DetectionPolicy
from core.mining.pm4py_adapter import MiningExecutionError
from core.mining.registry import EVENT_ALGORITHMS
from test_application_dataset import NOW, fail
from test_application_mapping import Setup, SOURCE, XES, mapping


def prepared(source=SOURCE, fmt=SourceFormat.CSV):
    s=Setup(source,fmt)
    s.allow(Action.READ_ANALYSIS)
    d=s.submit(); s.review(d); a=s.confirm(d); g=s.grant(a)
    cmd=CreateAnalysisCommand(revision=d.revision, approval_ref=a.approval_ref,
                              ingestion_authorization_ref=g.ingestion_authorization_ref)
    svc=DeterministicAnalysisService(repository=s.env.repo,authority=s.env.auth,
                                     source_readers=s.env.readers,clock=lambda:NOW)
    return s,cmd,svc


def execute(s,cmd,svc):
    return svc.create_analysis(cmd,context=s.ctx)


def snapshot(s,report):
    ref=report.metadata.ref
    return s.env.repo.get_analysis(AnalysisRef(analysis_id=ref.analysis_id,result_revision=ref.result_revision))


def blobs(s,report):
    return {b.role:b for b in snapshot(s,report).artifacts}


def assert_failed(s,svc,stage,code):
    record=svc.failed_attempts()[-1]
    assert record.stage==stage and record.error_code==code
    fail(Code.ANALYSIS_NOT_FOUND,s.env.repo.get_analysis,AnalysisRef(analysis_id=record.analysis_id))


@pytest.mark.parametrize('source,fmt,counts',[(SOURCE,SourceFormat.CSV,(2,1)),(XES,SourceFormat.XES,(1,1))])
def test_real_workflow(source,fmt,counts):
    s,cmd,svc=prepared(source,fmt)
    r=execute(s,cmd,svc); b=blobs(s,r); m=r.metadata
    assert (m.event_count,m.case_count)==counts
    assert m.execution_status=='completed'
    assert len(b)==8
    log=CanonicalEventLog.model_validate_json(b['canonical_log'].content)
    assert canonical_log_sha256(log)==m.artifacts.canonical_log_sha256
    mining=MiningResult.model_validate_json(b['mining_result'].content)
    detection=DetectionResult.model_validate_json(b['detection_result'].content)
    assert detection==r.detection
    assert detection.provenance.mining_artifact_ref==b['mining_result'].artifact_ref
    assert mining.original_capability_report==r.original_capabilities
    assert mining.execution_capability_report==r.execution_capabilities
    assert m.source.confirmed_mapping.approval_ref==cmd.approval_ref
    assert m.timestamp==NOW
    assert [(x.metric,x.value) for x in r.metrics]==list(zip(('event_count','case_count'),counts))
    assert svc.failed_attempts()==()


def test_report_envelope_and_definitions():
    s,cmd,svc=prepared(); r=execute(s,cmd,svc); b=blobs(s,r)
    doc=json.loads(b['report'].content); defs=json.loads(b['definitions'].content)
    assert doc['metadata']['ref']['analysis_id']==r.metadata.ref.analysis_id
    assert set(defs['items'])==set(module._json_value(r.metadata.definitions).values())
    assert 'mining_result' not in doc and 'detection' not in doc
    assert set(e.artifact_ref for e in r.evidence)<=set(x.artifact_ref for x in b.values())
    assert len({e.evidence_id for e in r.evidence})==len(r.evidence)
    assert all(e.result==r.metadata.ref for e in r.evidence)
    assert doc['candidate_bindings']==module._json_value(r.candidate_bindings)


def test_ranked_and_unranked_targets():
    source=b'case,activity,timestamp\n'+b''.join(
        f'{i},A,2026-01-01T10:00:00Z\n{i},B,2026-01-01T10:05:00Z\n{i},C,2026-01-01T10:06:00Z\n'.encode() for i in range(3))
    s,cmd,svc=prepared(source);r=execute(s,cmd,svc)
    groups=r.detection.ranking_groups
    assert groups and groups[0].entries[0].target.identity==('A','B')
    assert groups[0].entries[0].rank==1
    targets=r.detection.l1.targets+r.detection.l2.targets
    assert len(targets)==len(r.candidate_bindings)
    for t,b in zip(targets,r.candidate_bindings):
        assert t.target.identity==b.target_identity
        assert (b.ranking_group_id is not None)==(t.rank is not None)
    assert len(set(b.candidate_id for b in r.candidate_bindings))==len(targets)
    assert r.detection.l3.not_assessed


def test_single_assessment_and_detector_call(monkeypatch):
    from core.services import mining_service
    counts={'quality':0,'mining':0,'detection':0}
    def wrap(name,fn):
        def wrapped(*args,**kwargs):
            counts[name]+=1;return fn(*args,**kwargs)
        return wrapped
    monkeypatch.setattr(mining_service,'assess_quality_and_capabilities',wrap('quality',mining_service.assess_quality_and_capabilities))
    monkeypatch.setattr(module,'run_mining',wrap('mining',module.run_mining))
    monkeypatch.setattr(module,'run_detection',wrap('detection',module.run_detection))
    s,cmd,svc=prepared();execute(s,cmd,svc)
    assert counts=={'quality':1,'mining':1,'detection':1}


@pytest.mark.parametrize('field,code',[('approval_ref',Code.INGESTION_NOT_AUTHORIZED),('ingestion_authorization_ref',Code.INGESTION_NOT_AUTHORIZED)])
def test_forged_refs(field,code):
    s,cmd,svc=prepared()
    fail(code,execute,s,replace(cmd,**{field:'invented'}),svc)
    assert_failed(s,svc,'admission',code)


@pytest.mark.parametrize('action',[Action.EXECUTE_ANALYSIS,Action.READ_ANALYSIS])
def test_denied_permission(action,monkeypatch):
    s,cmd,svc=prepared();s.deny(action)
    monkeypatch.setattr(module,'run_mining',lambda *a,**k:pytest.fail('mining called'))
    fail(Code.AUTHORIZATION_DENIED,execute,s,cmd,svc)
    assert_failed(s,svc,'admission',Code.AUTHORIZATION_DENIED)


@pytest.mark.parametrize('which,code',[('grant',Code.INGESTION_NOT_AUTHORIZED),('approval',Code.APPROVAL_INVALID),('session',Code.AUTHENTICATION_REQUIRED)])
def test_revoked_after_detection(which,code,monkeypatch):
    s,cmd,svc=prepared(); original=module.run_detection
    def run(*a,**k):
        result=original(*a,**k)
        if which=='grant':s.env.auth.revoke_grant(cmd.ingestion_authorization_ref)
        elif which=='approval':s.env.auth.revoke_approval(cmd.approval_ref)
        else:s.env.ids.revoke(s.ctx.authentication_ref)
        return result
    monkeypatch.setattr(module,'run_detection',run)
    fail(code,execute,s,cmd,svc);assert_failed(s,svc,'publication',code)


def test_invalid_timestamp_no_mining(monkeypatch):
    s,cmd,svc=prepared(SOURCE.replace(b'2026-01-01T10:01:00Z',b'INVALID_SECRET'))
    monkeypatch.setattr(module,'run_mining',lambda *a,**k:pytest.fail('mining called'))
    err=fail(Code.INVALID_SOURCE,execute,s,cmd,svc)
    assert 'INVALID_SECRET' not in str(err)
    assert_failed(s,svc,'ingestion',Code.INVALID_SOURCE)


@pytest.mark.parametrize('target,stage',[('run_mining','mining'),('run_detection','detection')])
def test_unexpected_error_is_sanitized(target,stage,monkeypatch):
    s,cmd,svc=prepared()
    def crash(*a,**k):raise RuntimeError('SECRET traceback')
    monkeypatch.setattr(module,target,crash)
    err=fail(Code.INTERNAL_ERROR,execute,s,cmd,svc)
    assert 'SECRET' not in str(err)
    assert_failed(s,svc,stage,Code.INTERNAL_ERROR)


@pytest.mark.parametrize('field,value',[('mining_artifact_ref','wrong'),('canonical_log_sha256','0'*64),('mapping_revision_fingerprint','0'*64),('event_count',500)])
def test_wrong_detector_provenance(field,value,monkeypatch):
    s,cmd,svc=prepared();original=module.run_detection
    def corrupt(*a,**k):
        r=original(*a,**k)
        return r.model_copy(update={'provenance':r.provenance.model_copy(update={field:value})})
    monkeypatch.setattr(module,'run_detection',corrupt)
    fail(Code.ARTIFACT_INTEGRITY_ERROR,execute,s,cmd,svc)
    assert_failed(s,svc,'detection',Code.ARTIFACT_INTEGRITY_ERROR)


def test_wrong_mining_fingerprint(monkeypatch):
    s,cmd,svc=prepared();original=module.run_mining
    def corrupt(*a,**k):
        r=original(*a,**k)
        return replace(r,mining_result=r.mining_result.model_copy(update={'mapping_revision_fingerprint':'0'*64}))
    monkeypatch.setattr(module,'run_mining',corrupt)
    fail(Code.ARTIFACT_INTEGRITY_ERROR,execute,s,cmd,svc)
    assert_failed(s,svc,'mining',Code.ARTIFACT_INTEGRITY_ERROR)


def test_recognized_partial_failure(monkeypatch):
    s,cmd,svc=prepared()
    def failed(*a,**k):raise MiningExecutionError('synthetic fault')
    from core.services import mining_service
    monkeypatch.setattr(mining_service,'EVENT_ALGORITHMS',{**EVENT_ALGORITHMS,Capability.INTER_EVENT_GAPS:failed})
    r=execute(s,cmd,svc)
    assert r.metadata.execution_status=='completed_with_failures'
    assert r.detection.l1.execution_status.value=='failed' and not r.detection.l1.targets
    assert any(o.failure_code=='execution_error' for o in r.metadata.outcomes)
    assert snapshot(s,r).mapping_fingerprint==r.metadata.artifacts.mapping_revision_fingerprint
    assert svc.failed_attempts()==()


def test_repository_failure(monkeypatch):
    s,cmd,svc=prepared()
    def crash(*a,**k):raise OSError('secret path')
    monkeypatch.setattr(s.env.repo,'commit_analysis',crash)
    fail(Code.INTERNAL_ERROR,execute,s,cmd,svc);assert_failed(s,svc,'publication',Code.INTERNAL_ERROR)


def test_retry_new_identity():
    s,cmd,svc=prepared();a=execute(s,cmd,svc);b=execute(s,cmd,svc)
    assert a.metadata.ref!=b.metadata.ref
    assert snapshot(s,a).ref!=snapshot(s,b).ref
    assert set(e.evidence_id for e in a.evidence).isdisjoint(e.evidence_id for e in b.evidence)


def test_concurrent_new_analyses():
    s,cmd,svc=prepared()
    with ThreadPoolExecutor(max_workers=2) as pool:
        r=list(pool.map(lambda _:execute(s,cmd,svc),range(2)))
    assert len({x.metadata.ref.analysis_id for x in r})==2
    for a in r: assert snapshot(s,a).ref==a.metadata.ref


def test_result_is_not_storage_alias():
    s,cmd,svc=prepared();r=execute(s,cmd,svc);before=blobs(s,r)['detection_result'].content
    object.__setattr__(r.detection.provenance,'event_count',1234)
    assert blobs(s,r)['detection_result'].content==before


def test_clock_failure(monkeypatch):
    s,cmd,svc=prepared(); monkeypatch.setattr(svc,'_clock',lambda:None)
    fail(Code.ARTIFACT_INTEGRITY_ERROR,execute,s,cmd,svc)
    assert_failed(s,svc,'assembly',Code.ARTIFACT_INTEGRITY_ERROR)


def test_read_revocation_after_detection(monkeypatch):
    s,cmd,svc=prepared(); original=module.run_detection
    def run(*a,**k):
        r=original(*a,**k);s.deny(Action.READ_ANALYSIS);return r
    monkeypatch.setattr(module,'run_detection',run)
    fail(Code.AUTHORIZATION_DENIED,execute,s,cmd,svc);assert_failed(s,svc,'publication',Code.AUTHORIZATION_DENIED)


def test_explicit_queue_evidence_preserved():
    from core.models.mapping import EventLogMapping
    source=b'case,activity,timestamp,start,queue\n'+b''.join(
        f'{i},A,2026-01-01T10:01:00Z,2026-01-01T10:00:00Z,2026-01-01T10:00:00Z\n'
        f'{i},B,2026-01-01T10:05:00Z,2026-01-01T10:03:00Z,2026-01-01T10:01:00Z\n'
        .encode() for i in range(3))
    s=Setup(source);s.allow(Action.READ_ANALYSIS)
    payload=mapping(s.profile).to_contract_dict()
    payload['field_mapping'].update(start_timestamp={'scope':'csv_column','name':'start'},
                                    queue_entry={'scope':'csv_column','name':'queue'})
    d=s.submit(EventLogMapping.model_validate(payload));s.review(d);a=s.confirm(d);g=s.grant(a)
    cmd=CreateAnalysisCommand(revision=d.revision,approval_ref=a.approval_ref,
                              ingestion_authorization_ref=g.ingestion_authorization_ref)
    svc=DeterministicAnalysisService(repository=s.env.repo,authority=s.env.auth,
                                     source_readers=s.env.readers,clock=lambda:NOW)
    r=execute(s,cmd,svc)
    l2={t.target.identity:t for t in r.detection.l2.targets}
    assert l2[('B',)].statistics.mean_seconds==120
    assert l2[('B',)].rank==1
    assert l2[('A',)].ranking_status.value=='no_positive_signal'
    assert r.detection.l1.targets[0].statistics.mean_seconds==240
    bindings={(b.evidence_category,b.target_identity):b for b in r.candidate_bindings}
    assert bindings[('L2_queue_candidate',('B',))].ranking_group_id is not None
    assert bindings[('L2_queue_candidate',('A',))].ranking_group_id is None
    assert r.detection.l3.not_assessed


def test_profile_configuration_guard_even_with_low_level_grant():
    from application.application_service_protocol import AuthorizeIngestionCommand, SubmitMappingCommand
    from application.domain_validation import prepare_mapping_snapshot
    from application.repository import MappingRecord
    from core.models.mapping import EventLogMapping
    s=Setup();s.allow(Action.READ_ANALYSIS)
    payload=mapping(s.profile).to_contract_dict()
    payload['transformations']['csv']['encoding']='ascii'
    m=EventLogMapping.model_validate(payload)
    snap=prepare_mapping_snapshot(SubmitMappingCommand(dataset=s.identity,mapping=m),
        stored_dataset=s.identity,stored_format=s.profile.source_format)
    s.env.repo.save_mapping(MappingRecord(document_ref='low-level',snapshot=snap))
    a=s.env.auth.confirm_mapping(snap.revision,context=s.ctx)
    g=s.env.auth.request_ingestion_authorization(AuthorizeIngestionCommand(
        revision=snap.revision,approval_ref=a.approval_ref),context=s.ctx)
    cmd=CreateAnalysisCommand(revision=snap.revision,approval_ref=a.approval_ref,
                              ingestion_authorization_ref=g.ingestion_authorization_ref)
    svc=DeterministicAnalysisService(repository=s.env.repo,authority=s.env.auth,
                                     source_readers=s.env.readers,clock=lambda:NOW)
    fail(Code.SOURCE_PROFILE_INVALID,execute,s,cmd,svc)
    assert_failed(s,svc,'admission',Code.SOURCE_PROFILE_INVALID)


def test_server_side_policy_persisted():
    s,cmd,_=prepared(); policy=DetectionPolicy(min_observations=5,min_distinct_cases=4)
    svc=DeterministicAnalysisService(repository=s.env.repo,authority=s.env.auth,
                                     source_readers=s.env.readers,clock=lambda:NOW,policy=policy)
    r=execute(s,cmd,svc); b=blobs(s,r)
    assert r.detection.policy==policy
    defs=json.loads(b['definitions'].content)
    assert defs['items'][r.metadata.definitions.detector_config_ref]==policy.model_dump(mode='json')
