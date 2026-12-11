"""Trusted demo authority conformance against the unchanged Core provider ports."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from application.application_service_protocol import (
    ActorContext, ApplicationError, ApplicationErrorCode as Code,
    AuthorizeIngestionCommand, CreateAnalysisCommand, SubmitMappingCommand,
)
from application.authorization import (
    Action, AuthorizationService, InMemoryAccessPolicy, InMemoryIdentityProvider, Session,
)
from application.domain_validation import prepare_mapping_snapshot
from application.repository import MappingRecord, InMemoryArtifactRepository
from core.ingestion.csv_reader import CsvReader
from core.ingestion.source_reader import SourceReaderRegistry
from core.ingestion.xes_reader import XesReader
from core.models.common import SourceFormat
from core.models.mapping import EventLogMapping
from core.models.mapping_revision import snapshot_mapping, revision_fingerprint
from core.services.ingestion_service import IngestionService
from core.services.ingestion_authorization import IngestionAuthorizationRequest

# Shared deterministic fixture constructors; these do not supply authorization.
from test_application_repository import dataset, mapping

NOW = datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)
SOURCE = b"case,activity,timestamp\n001,A,2026-01-01T10:00:00Z\n001,B,2026-01-01T10:01:00Z\n"


def fail(code, fn, *args, **kwargs):
    with pytest.raises(ApplicationError) as caught:
        fn(*args, **kwargs)
    assert caught.value.code == code
    assert caught.value.details
    return caught.value


class Env:
    def __init__(self):
        self.now=NOW
        self.repo=InMemoryArtifactRepository()
        self.dataset=self.repo.save_dataset(dataset(content=SOURCE))
        self.mapping=self.repo.save_mapping(mapping(self.dataset))
        self.revision=self.mapping.snapshot.revision
        self.identities=InMemoryIdentityProvider()
        self.policy=InMemoryAccessPolicy()
        self.readers=SourceReaderRegistry({SourceFormat.CSV:CsvReader(),SourceFormat.XES:XesReader()})
        self.auth=AuthorizationService(repository=self.repo,identities=self.identities,policy=self.policy,
            source_readers=self.readers,clock=lambda:self.now,grant_ttl=timedelta(minutes=5))
        self.human=self.actor("alice","human","alice-session")
        self.other=self.actor("bob","human","bob-session")
        self.agent=self.actor("agent","agent","agent-session")
        self.service=self.actor("service","service","service-session")
        self.permissions(self.human,self.dataset.profile.identity)

    def actor(self, actor_ref, kind, ref, expiry=NOW+timedelta(hours=1)):
        self.identities.provision(Session(actor_ref=actor_ref,actor_kind=kind,authentication_ref=ref,expires_at=expiry))
        return ActorContext(actor_ref=actor_ref,actor_kind=kind,authentication_ref=ref,request_id="request-1")

    def permissions(self, actor, identity):
        for action in Action:
            self.policy.allow(actor.actor_ref,actor.actor_kind,action,None if action==Action.REGISTER_DATASET else identity)

    def confirm(self):
        return self.auth.confirm_mapping(self.revision,context=self.human)

    def grant(self, approval):
        return self.auth.request_ingestion_authorization(AuthorizeIngestionCommand(revision=self.revision,
                    approval_ref=approval.approval_ref),context=self.human)

    def command(self):
        approval=self.confirm(); grant=self.grant(approval)
        return CreateAnalysisCommand(revision=self.revision,approval_ref=approval.approval_ref,
                            ingestion_authorization_ref=grant.ingestion_authorization_ref)

    def binding(self):
        return self.auth.prepare_ingestion(self.command(),context=self.human)

    def expected(self,binding):
        m=binding.confirmed_mapping()
        return IngestionAuthorizationRequest(authorization_ref=binding.command.ingestion_authorization_ref,
            input_sha256=m.input_sha256,source_format=m.source_format,mapping_id=m.mapping_id,mapping_version=m.mapping_version,
            fingerprint_version="p05:mapping-revision:v1",revision_fingerprint=revision_fingerprint(binding.confirmed_bytes),
            approval_ref=binding.command.approval_ref)

    def ingest(self,binding,source=None,mapping=None):
        svc=IngestionService(approval_reader=binding,authorizer=binding,source_readers=self.readers)
        return svc.ingest(binding.source_bytes if source is None else source,
                          binding.confirmed_mapping() if mapping is None else mapping,
                          authorization_ref=binding.command.ingestion_authorization_ref,quality_report_ref="quality-fixture")


@pytest.fixture
def env():
    return Env()


def test_trusted_identity(env):
    assert env.auth.authenticate(env.human).actor_ref=="alice"


@pytest.mark.parametrize("field,value",[("actor_ref","bob"),("actor_kind","agent"),("authentication_ref","invented"),("request_id",""),("actor_kind","admin")])
def test_forged_context(env,field,value):
    fail(Code.AUTHENTICATION_REQUIRED,env.auth.authenticate,replace(env.human,**{field:value}))


def test_revoked_session_not_reprovisioned(env):
    old=env.auth.authenticate(env.human); env.identities.revoke(old.authentication_ref)
    fail(Code.AUTHENTICATION_REQUIRED,env.auth.authenticate,env.human)
    with pytest.raises(ValueError): env.identities.provision(old)


def test_session_expiration_boundary(env):
    env.now=NOW+timedelta(hours=1)
    fail(Code.AUTHENTICATION_REQUIRED,env.auth.authenticate,env.human)


@pytest.mark.parametrize("kind",["agent","service"])
def test_human_only_even_with_acl(env,kind):
    actor=getattr(env,kind); env.permissions(actor,env.dataset.profile.identity)
    fail(Code.AUTHORIZATION_DENIED,env.auth.confirm_mapping,env.revision,context=actor)
    approval=env.confirm()
    fail(Code.AUTHORIZATION_DENIED,env.auth.request_ingestion_authorization,
        AuthorizeIngestionCommand(revision=env.revision,approval_ref=approval.approval_ref),context=actor)


@pytest.mark.parametrize("action",[a for a in Action if a is not Action.REGISTER_DATASET])
def test_default_deny_per_action(env,action):
    fail(Code.AUTHORIZATION_DENIED,env.auth.require_access,env.other,action,env.dataset.profile.identity)
    assert env.auth.require_access(env.human,action,env.dataset.profile.identity).actor_ref=="alice"


def test_registration_permission_is_separate(env):
    assert env.auth.require_access(env.human,Action.REGISTER_DATASET,None).actor_ref=="alice"
    fail(Code.AUTHORIZATION_DENIED,env.auth.require_access,env.other,Action.REGISTER_DATASET,None)
    fail(Code.AUTHORIZATION_DENIED,env.auth.require_access,env.human,Action.READ_PROFILE,None)


def test_exact_dataset_scope_even_same_bytes(env):
    d=env.repo.save_dataset(dataset("other",content=SOURCE))
    fail(Code.AUTHORIZATION_DENIED,env.auth.require_access,env.human,Action.READ_PROFILE,d.profile.identity)
    fail(Code.AUTHORIZATION_DENIED,env.auth.require_access,env.human,Action.READ_PROFILE,
        replace(env.dataset.profile.identity,input_sha256="0"*64))


def test_confirm_preserves_proposal_and_fingerprint(env):
    approval=env.confirm(); assert approval.actor_ref=="alice" and approval.confirmed_at==NOW
    assert env.repo.get_mapping(env.revision)==env.mapping
    assert approval.draft.revision_fingerprint==env.mapping.snapshot.fingerprint
    grant=env.grant(approval)
    b=env.auth.prepare_ingestion(CreateAnalysisCommand(revision=env.revision,approval_ref=approval.approval_ref,
        ingestion_authorization_ref=grant.ingestion_authorization_ref),context=env.human)
    assert revision_fingerprint(snapshot_mapping(b.confirmed_mapping()))==env.mapping.snapshot.fingerprint
    assert b.confirmed_mapping().approval.approval_ref==approval.approval_ref


def test_confirm_requires_access_before_repository_lookup(env):
    missing=replace(env.revision,dataset=replace(env.revision.dataset,dataset_id="missing"))
    fail(Code.AUTHORIZATION_DENIED,env.auth.confirm_mapping,missing,context=env.human)


def test_semantic_failure_never_confirms(env):
    raw=EventLogMapping.model_validate_json(env.mapping.snapshot.content).to_contract_dict()
    raw["mapping_version"]=2; raw["field_mapping"]["activity"]["name"]="missing-column"
    proposed=EventLogMapping.model_validate(raw)
    snap=prepare_mapping_snapshot(SubmitMappingCommand(dataset=env.dataset.profile.identity,mapping=proposed),
        stored_dataset=env.dataset.profile.identity,stored_format=SourceFormat.CSV)
    m=env.repo.save_mapping(MappingRecord(document_ref="bad-doc",snapshot=snap))
    fail(Code.INVALID_MAPPING,env.auth.confirm_mapping,m.snapshot.revision,context=env.human)
    assert not env.auth._approvals


def test_mapping_source_reader_failure_never_confirms(env):
    d=env.repo.save_dataset(dataset("bad",content=b"\xff\xfe\xff"))
    m=env.repo.save_mapping(mapping(d)); env.permissions(env.human,d.profile.identity)
    fail(Code.INVALID_MAPPING,env.auth.confirm_mapping,m.snapshot.revision,context=env.human)
    assert not env.auth._approvals


def test_confirmation_does_not_issue_grant(env):
    a=env.confirm(); assert not env.auth._grants
    fail(Code.INGESTION_NOT_AUTHORIZED,env.auth.prepare_ingestion,
        CreateAnalysisCommand(revision=env.revision,approval_ref=a.approval_ref,ingestion_authorization_ref="unknown"),context=env.human)


def test_grant_has_distinct_ref(env):
    a=env.confirm(); g=env.grant(a)
    assert g.approval_ref==a.approval_ref and g.ingestion_authorization_ref!=a.approval_ref
    assert g.revision_fingerprint==a.draft.revision_fingerprint


def test_unknown_approval(env):
    fail(Code.APPROVAL_INVALID,env.auth.request_ingestion_authorization,
        AuthorizeIngestionCommand(revision=env.revision,approval_ref="unknown"),context=env.human)


def test_cross_actor_grant_denied_even_with_acl(env):
    a=env.confirm(); env.permissions(env.other,env.dataset.profile.identity)
    fail(Code.AUTHORIZATION_DENIED,env.auth.request_ingestion_authorization,
        AuthorizeIngestionCommand(revision=env.revision,approval_ref=a.approval_ref),context=env.other)


def test_execute_acl_required_to_issue_grant(env):
    a=env.confirm(); env.policy.deny("alice","human",Action.EXECUTE_ANALYSIS,env.dataset.profile.identity)
    fail(Code.AUTHORIZATION_DENIED,env.grant,a)


def test_approval_wrong_revision(env):
    a=env.confirm(); m=env.repo.save_mapping(mapping(env.dataset,2))
    fail(Code.APPROVAL_INVALID,env.auth.request_ingestion_authorization,
        AuthorizeIngestionCommand(revision=m.snapshot.revision,approval_ref=a.approval_ref),context=env.human)


def test_cross_dataset_approval_even_same_fingerprint(env):
    a=env.confirm(); d=env.repo.save_dataset(dataset("other",content=SOURCE)); m=env.repo.save_mapping(mapping(d))
    assert m.snapshot.fingerprint==env.mapping.snapshot.fingerprint
    env.permissions(env.human,d.profile.identity)
    fail(Code.APPROVAL_INVALID,env.auth.request_ingestion_authorization,
        AuthorizeIngestionCommand(revision=m.snapshot.revision,approval_ref=a.approval_ref),context=env.human)


@pytest.mark.parametrize("mutation",["approval","grant","revision","dataset","actor","session"])
def test_execution_binding(env,mutation):
    c=env.command(); actor=env.human
    if mutation=="approval": c=replace(c,approval_ref="other")
    elif mutation=="grant": c=replace(c,ingestion_authorization_ref="other")
    elif mutation=="revision": c=replace(c,revision=env.repo.save_mapping(mapping(env.dataset,2)).snapshot.revision)
    elif mutation=="dataset":
        d=env.repo.save_dataset(dataset("other",content=SOURCE)); env.permissions(actor,d.profile.identity)
        c=replace(c,revision=env.repo.save_mapping(mapping(d)).snapshot.revision)
    elif mutation=="actor":
        actor=env.other; env.permissions(actor,env.dataset.profile.identity)
    else: actor=env.actor("alice","human","new-session")
    fail(Code.INGESTION_NOT_AUTHORIZED,env.auth.prepare_ingestion,c,context=actor)


@pytest.mark.parametrize("field,value",[("authorization_ref","other"),("input_sha256","0"*64),("source_format",SourceFormat.XES),
    ("mapping_id","other"),("mapping_version",2),("fingerprint_version","other"),("revision_fingerprint","0"*64),("approval_ref","other")])
def test_core_request_exact_match(env,field,value):
    b=env.binding(); expected=env.expected(b)
    assert b.is_authorized(expected) is True
    assert b.is_authorized(IngestionAuthorizationRequest.model_validate({**expected.model_dump(),field:value})) is False


def test_core_approval_reader_scoped(env):
    b=env.binding(); assert b.get_approval("other") is None
    a=b.get_approval(b.command.approval_ref); assert a.status=="active"
    assert a is not b.get_approval(b.command.approval_ref)


@pytest.mark.parametrize("kind",["approval","grant","session","policy","expiry"])
def test_revocation_after_prepare_denies_at_core_boundary(env,kind):
    b=env.binding(); expected=env.expected(b)
    if kind=="approval": env.auth.revoke_approval(b.command.approval_ref)
    elif kind=="grant": env.auth.revoke_grant(b.command.ingestion_authorization_ref)
    elif kind=="session": env.identities.revoke(env.human.authentication_ref)
    elif kind=="policy": env.policy.deny("alice","human",Action.EXECUTE_ANALYSIS,env.dataset.profile.identity)
    else: env.now=NOW+timedelta(minutes=5)
    assert b.is_authorized(expected) is False
    assert b.get_approval(b.command.approval_ref) is None
    result=env.ingest(b); assert not result.is_successful and result.canonical_log is None


def test_revoked_approval_cannot_issue_grant(env):
    a=env.confirm(); env.auth.revoke_approval(a.approval_ref)
    fail(Code.APPROVAL_INVALID,env.grant,a)


def test_grant_expiry_bounded_by_session(env):
    actor=env.actor("alice","human","short-session",NOW+timedelta(seconds=30))
    a=env.auth.confirm_mapping(env.revision,context=actor)
    g=env.auth.request_ingestion_authorization(AuthorizeIngestionCommand(revision=env.revision,approval_ref=a.approval_ref),context=actor)
    assert env.auth._grants[g.ingestion_authorization_ref].expires_at==NOW+timedelta(seconds=30)


def test_real_core_ingestion(env):
    b=env.binding(); result=env.ingest(b)
    assert result.is_successful and result.normalized_event_count==2
    assert result.canonical_log is not None


def test_core_rejects_tampered_mapping(env):
    b=env.binding(); m=b.confirmed_mapping()
    altered=EventLogMapping.model_validate({**m.to_contract_dict(),"case_notion":"different"})
    assert not env.ingest(b,mapping=altered).is_successful


def test_core_rejects_tampered_source(env):
    b=env.binding(); assert not env.ingest(b,source=SOURCE+b"\n").is_successful


def test_repeated_execution_within_session_is_explicit_candidate_policy(env):
    b=env.binding(); assert env.ingest(b).is_successful
    b2=env.auth.prepare_ingestion(b.command,context=replace(env.human,request_id="request-2"))
    assert env.ingest(b2).is_successful


@pytest.mark.parametrize("response",[1,"yes",None,False])
def test_policy_non_boolean_true_denied(env,response):
    class Policy:
        def permits(self,*args): return response
    env.auth._policy=Policy()
    fail(Code.AUTHORIZATION_DENIED,env.auth.require_access,env.human,Action.READ_PROFILE,env.dataset.profile.identity)


@pytest.mark.parametrize("provider",["identity","policy","clock"])
def test_provider_exceptions_sanitized(env,provider):
    def bad(*args): raise RuntimeError("PRIVATE_SECRET")
    if provider=="identity": env.identities.resolve=bad
    elif provider=="policy": env.policy.permits=bad
    else: env.auth._clock=bad
    error=fail(Code.AUTHORIZATION_CHECK_FAILED,env.auth.require_access,env.human,Action.READ_PROFILE,env.dataset.profile.identity)
    assert "PRIVATE_SECRET" not in str(error) and all("PRIVATE_SECRET" not in d.issue for d in error.details)


def test_concurrent_confirmations_have_distinct_refs(env):
    with ThreadPoolExecutor(max_workers=8) as pool:
        entries=list(pool.map(lambda _:env.confirm(),range(16)))
    assert len({x.approval_ref for x in entries})==16
    assert all(x.draft.revision_fingerprint==env.mapping.snapshot.fingerprint for x in entries)
