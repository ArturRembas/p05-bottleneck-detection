"""Trusted runtime composition and opt-in owner provisioning; no REST surface."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from inspect import signature

import pytest

from application import dataset_service
from application.application_service import ApplicationService, create_demo_runtime
from application.application_service_protocol import (
    ActorContext, AnalysisService, ApplicationError, ApplicationErrorCode as Code,
    AuthorizeIngestionCommand, CreateAnalysisCommand, SubmitMappingCommand,
)
from application.authorization import Action, OWNER_WORKFLOW_ACTIONS, Session
from core.ingestion.csv_reader import CsvReader
from core.ingestion.source_reader import SourceReaderRegistry
from core.ingestion.xes_reader import XesReader
from core.models.common import SourceFormat
from test_application_dataset import NOW, cmd, fail, settings
from test_application_mapping import SOURCE, XES, mapping
from test_application_facade import ref


def readers():
    return SourceReaderRegistry({SourceFormat.CSV: CsvReader(), SourceFormat.XES: XesReader()})


def add_actor(runtime, actor='alice', kind='human', *, registration=False, session_ref=None):
    auth_ref = session_ref or actor+'-session'
    runtime.administration.provision_session(Session(actor_ref=actor, actor_kind=kind,
        authentication_ref=auth_ref, expires_at=NOW+timedelta(hours=1)))
    if registration:
        runtime.administration.allow(actor, kind, Action.REGISTER_DATASET, None)
    return ActorContext(actor_ref=actor, actor_kind=kind, authentication_ref=auth_ref, request_id='request')


def setup(**kwargs):
    runtime = create_demo_runtime(source_readers=readers(), clock=lambda: NOW, **kwargs)
    return runtime, add_actor(runtime, registration=True)


def prepare(runtime, ctx, p, m=None):
    svc = runtime.service
    d = svc.submit_mapping(SubmitMappingCommand(dataset=p.identity, mapping=m or mapping(p)), context=ctx)
    assert svc.propose_mapping(p.identity.dataset_id, d.mapping_document_ref, context=ctx).diagnostics.is_valid
    assert svc.get_mapping_document(p.identity.dataset_id, d.mapping_document_ref, context=ctx).draft == d
    a = svc.confirm_mapping(d.revision, context=ctx)
    g = svc.request_ingestion_authorization(AuthorizeIngestionCommand(revision=d.revision,
        approval_ref=a.approval_ref), context=ctx)
    return d, CreateAnalysisCommand(revision=d.revision, approval_ref=a.approval_ref,
        ingestion_authorization_ref=g.ingestion_authorization_ref)


def test_runtime_port_and_capability_separation():
    r, _ = setup(owner_provisioning=True)
    methods = {n for n, v in vars(AnalysisService).items() if not n.startswith('_') and callable(v)}
    assert {n for n, v in vars(type(r.service)).items() if not n.startswith('_') and callable(v)} == methods | {"get_activity_performance", "list_cases", "get_case_detail"}
    for n in methods:
        assert signature(getattr(ApplicationService, n)) == signature(getattr(AnalysisService, n))
    assert {n for n in dir(r.configured_registration) if not n.startswith('_')} == {'register_with_settings'}
    assert not hasattr(r.service, 'administration') and not hasattr(r.service, 'register_with_settings')
    assert not hasattr(r.configured_registration, 'revoke_grant')


def test_default_is_deny_by_default():
    r, ctx = setup()
    p = r.service.register_dataset(cmd(SOURCE), context=ctx)
    fail(Code.AUTHORIZATION_DENIED, r.service.get_dataset_profile, p.identity, context=ctx)


def test_fresh_runtime_has_no_implicit_identity_or_registration():
    r = create_demo_runtime(source_readers=readers(), owner_provisioning=True, clock=lambda: NOW)
    ctx = ActorContext(actor_ref='alice', actor_kind='human', authentication_ref='alice-session', request_id='req')
    fail(Code.AUTHENTICATION_REQUIRED, r.service.register_dataset, cmd(SOURCE), context=ctx)
    add_actor(r)
    fail(Code.AUTHORIZATION_DENIED, r.service.register_dataset, cmd(SOURCE), context=ctx)


@pytest.mark.parametrize('kind', ['agent','service'])
def test_nonhuman_owner_registration_denied_before_reader(kind, monkeypatch):
    rr = readers()
    r = create_demo_runtime(source_readers=rr, owner_provisioning=True, clock=lambda: NOW)
    ctx = add_actor(r, 'nonhuman', kind, registration=True)
    def forbidden(*args, **kwargs):
        pytest.fail('reader invoked for nonhuman owner registration')
    monkeypatch.setattr(rr, 'read', forbidden)
    fail(Code.AUTHORIZATION_DENIED, r.service.register_dataset, cmd(SOURCE), context=ctx)
    assert not r.administration._repository._datasets


@pytest.mark.parametrize('source,fmt,counts', [(SOURCE, SourceFormat.CSV,(2,1)),(XES,SourceFormat.XES,(1,1))])
def test_owner_workflow_without_dataset_permission_fixture(source,fmt,counts):
    r, ctx = setup(owner_provisioning=True)
    p = r.service.register_dataset(cmd(source,fmt),context=ctx)
    assert r.service.get_dataset_profile(p.identity,context=ctx)==p
    _, c = prepare(r,ctx,p)
    result = r.service.create_analysis(c,context=ctx)
    assert (result.metadata.event_count,result.metadata.case_count)==counts
    assert result.metadata.execution_status=='completed'
    f=ref(result)
    assert r.service.get_analysis(f,context=ctx)==result.metadata
    assert r.service.get_analysis_report(f,context=ctx)==result
    assert r.service.get_bottlenecks(f,context=ctx).detection==result.detection
    assert r.service.get_kpis(f,context=ctx).metrics==result.metrics
    assert r.service.get_frequency_dfg(f,context=ctx).dfg is not None
    for e in result.evidence:
        assert r.service.get_evidence(f,e.evidence_id,context=ctx)==e


def test_exact_owner_acl_no_approval_or_grant():
    r,ctx=setup(owner_provisioning=True)
    p=r.service.register_dataset(cmd(SOURCE),context=ctx)
    admin=r.administration
    session=admin._authority.authenticate(ctx)
    assert {a for a in Action if a is not Action.REGISTER_DATASET and admin._policy.permits(session,a,p.identity)}==set(OWNER_WORKFLOW_ACTIONS)
    assert len(OWNER_WORKFLOW_ACTIONS)==8
    assert not admin._authority._approvals and not admin._authority._grants


def test_same_bytes_two_humans_are_isolated():
    r,alice=setup(owner_provisioning=True); bob=add_actor(r,'bob',registration=True)
    p=r.service.register_dataset(cmd(SOURCE),context=alice)
    q=r.service.register_dataset(cmd(SOURCE),context=bob)
    assert p.identity.input_sha256==q.identity.input_sha256 and p.identity!=q.identity
    for ctx,owned,foreign in [(alice,p,q),(bob,q,p)]:
        assert r.service.get_dataset_profile(owned.identity,context=ctx)==owned
        fail(Code.AUTHORIZATION_DENIED,r.service.get_dataset_profile,foreign.identity,context=ctx)
        fail(Code.AUTHORIZATION_DENIED,r.service.submit_mapping,SubmitMappingCommand(dataset=foreign.identity,mapping=mapping(foreign)),context=ctx)


def test_no_inheritance_for_agent_explicit_narrow_delegation():
    r,ctx=setup(owner_provisioning=True); agent=add_actor(r,'helper','agent')
    p=r.service.register_dataset(cmd(SOURCE),context=ctx)
    fail(Code.AUTHORIZATION_DENIED,r.service.get_dataset_profile,p.identity,context=agent)
    r.administration.allow(agent.actor_ref,agent.actor_kind,Action.READ_PROFILE,p.identity)
    assert r.service.get_dataset_profile(p.identity,context=agent)==p
    fail(Code.AUTHORIZATION_DENIED,r.service.submit_mapping,SubmitMappingCommand(dataset=p.identity,mapping=mapping(p)),context=agent)
    with pytest.raises(ValueError):
        r.administration.allow(agent.actor_ref,agent.actor_kind,Action.CONFIRM_MAPPING,p.identity)


def test_configured_registration_full_workflow():
    r,ctx=setup(owner_provisioning=True)
    b=SOURCE.replace(b',',b';')
    p=r.configured_registration.register_with_settings(cmd(b),context=ctx,csv_settings=settings(delimiter=';'))
    assert r.service.get_dataset_profile(p.identity,context=ctx)==p
    assert [a.name for a in p.attributes]==['case','activity','timestamp']
    m=mapping(p); tr=m.to_contract_dict()['transformations']; tr['csv']['delimiter']=';'
    from core.models.mapping import EventLogMapping
    m=EventLogMapping.model_validate({**m.to_contract_dict(),'transformations':tr})
    _,c=prepare(r,ctx,p,m)
    assert r.service.create_analysis(c,context=ctx).metadata.event_count==2


def test_configured_registration_requires_auth():
    r,ctx=setup(owner_provisioning=True)
    fail(Code.AUTHENTICATION_REQUIRED,r.configured_registration.register_with_settings,cmd(SOURCE),context=replace(ctx,authentication_ref='invented'),csv_settings=settings())


def test_invalid_source_no_acl_or_storage():
    r,ctx=setup(owner_provisioning=True)
    a=r.administration; before=a._policy._allowed.copy()
    fail(Code.SOURCE_PROFILE_INVALID,r.service.register_dataset,cmd(b'case,activity\n'),context=ctx)
    assert a._policy._allowed==before and not a._repository._datasets


def test_repository_failure_no_owner_acl(monkeypatch):
    r,ctx=setup(owner_provisioning=True); a=r.administration; before=a._policy._allowed.copy()
    def reject(record):
        raise ApplicationError(Code.ARTIFACT_INTEGRITY_ERROR,'injected repository rejection')
    monkeypatch.setattr(a._repository,'save_dataset',reject)
    with pytest.raises(ApplicationError) as err: r.service.register_dataset(cmd(SOURCE),context=ctx)
    assert err.value.code==Code.ARTIFACT_INTEGRITY_ERROR
    assert a._policy._allowed==before and not a._repository._datasets


def test_collision_does_not_grant_foreign_dataset(monkeypatch):
    r,alice=setup(owner_provisioning=True); bob=add_actor(r,'bob',registration=True)
    class Fixed:
        hex='fixed'
    monkeypatch.setattr(dataset_service,'uuid4',lambda:Fixed())
    p=r.service.register_dataset(cmd(SOURCE),context=alice)
    before=r.administration._policy._allowed.copy()
    fail(Code.ARTIFACT_INTEGRITY_ERROR,r.service.register_dataset,cmd(SOURCE),context=bob)
    assert r.administration._policy._allowed==before
    fail(Code.AUTHORIZATION_DENIED,r.service.get_dataset_profile,p.identity,context=bob)


def test_registration_permission_rechecked_at_publication(monkeypatch):
    r,ctx=setup(owner_provisioning=True); a=r.administration; policy=a._policy
    original=policy.publish_owned_dataset
    def deny_then_publish(session,record,*,repository):
        a.deny(ctx.actor_ref,ctx.actor_kind,Action.REGISTER_DATASET,None)
        return original(session,record,repository=repository)
    monkeypatch.setattr(policy,'publish_owned_dataset',deny_then_publish)
    fail(Code.AUTHORIZATION_DENIED,r.service.register_dataset,cmd(SOURCE),context=ctx)
    assert not policy._allowed and not a._repository._datasets


def test_concurrent_owner_registrations():
    r,ctx=setup(owner_provisioning=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        ps=list(pool.map(lambda _:r.service.register_dataset(cmd(SOURCE),context=ctx),range(8)))
    assert len({p.identity for p in ps})==8
    for p in ps: assert r.service.get_dataset_profile(p.identity,context=ctx)==p


def test_admin_allow_and_deny_exact_scope():
    r,ctx=setup(owner_provisioning=True); bob=add_actor(r,'bob')
    p=r.service.register_dataset(cmd(SOURCE),context=ctx)
    a=r.administration
    fail(Code.DATASET_ID_MISMATCH,a.allow,bob.actor_ref,bob.actor_kind,Action.READ_PROFILE,replace(p.identity,input_sha256='0'*64))
    a.allow(bob.actor_ref,bob.actor_kind,Action.READ_PROFILE,p.identity)
    assert r.service.get_dataset_profile(p.identity,context=bob)==p
    a.deny(bob.actor_ref,bob.actor_kind,Action.READ_PROFILE,p.identity)
    fail(Code.AUTHORIZATION_DENIED,r.service.get_dataset_profile,p.identity,context=bob)


@pytest.mark.parametrize('target', ['approval','grant','session'])
def test_administrative_revocation(target):
    r,ctx=setup(owner_provisioning=True)
    p=r.service.register_dataset(cmd(SOURCE),context=ctx); _,c=prepare(r,ctx,p)
    if target=='approval':
        r.administration.revoke_approval(c.approval_ref); code=Code.APPROVAL_INVALID
    elif target=='grant':
        r.administration.revoke_grant(c.ingestion_authorization_ref); code=Code.INGESTION_NOT_AUTHORIZED
    else:
        r.administration.revoke_session(ctx.authentication_ref); code=Code.AUTHENTICATION_REQUIRED
    fail(code,r.service.create_analysis,c,context=ctx)


def test_runtime_instances_isolated():
    r,ctx=setup(owner_provisioning=True); p=r.service.register_dataset(cmd(SOURCE),context=ctx)
    other,_=setup(owner_provisioning=True)
    fail(Code.AUTHORIZATION_DENIED,other.service.get_dataset_profile,p.identity,context=ctx)
