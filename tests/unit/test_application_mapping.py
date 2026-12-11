"""Mapping lifecycle through real reader, repository and authority ports."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta

import pytest
from application.application_service_protocol import (
    ApplicationErrorCode as Code, AuthorizeIngestionCommand, CreateAnalysisCommand,
    SubmitMappingCommand,
)
from application.authorization import Action, Session
from application.domain_validation import prepare_mapping_snapshot
from application.mapping_service import MappingService
from application.repository import MappingRecord
from core.models.common import SourceFormat
from core.models.mapping import EventLogMapping
from core.models.mapping_revision import revision_fingerprint
from core.services.ingestion_service import IngestionService
from test_application_dataset import Env, NOW, cmd, settings, fail

SOURCE = b"case,activity,timestamp\n001,A,2026-01-01T10:00:00Z\n001,B,2026-01-01T10:01:00Z\n"
XES = b'<log><trace><string key="concept:name" value="001"/><event><string key="concept:name" value="A"/><date key="time:timestamp" value="2026-01-01T10:00:00Z"/></event></trace></log>'


def mapping(profile, version=1, **changes):
    csv = profile.source_format == SourceFormat.CSV
    fields = {k: {"scope": "csv_column", "name": n} for k, n in
              [("case_id", "case"), ("activity", "activity"), ("timestamp", "timestamp")]} if csv else {
        "case_id": {"scope":"xes_trace_attribute", "name":"concept:name"},
        "activity": {"scope":"xes_event_attribute", "name":"concept:name"},
        "timestamp": {"scope":"xes_event_attribute", "name":"time:timestamp"}}
    transforms = dict(timestamp_format="ISO8601", identifier_policy="preserve_string",
        null_policy="empty_or_blank", ordering="timestamp_then_source_event_index")
    if csv:
        transforms["csv"] = dict(encoding="utf-8", delimiter=",", quotechar='"', header=True)
    payload = dict(schema_version="0.1.0", mapping_id="mapping-1", mapping_version=version,
        input_sha256=profile.identity.input_sha256, source_format=profile.source_format.value,
        case_notion="order", field_mapping=fields, timestamp_semantics="completion",
        transformations=transforms, approval={"status":"proposed"})
    payload.update(changes)
    return EventLogMapping.model_validate(payload)


class Setup:
    def __init__(self, source=SOURCE, fmt=SourceFormat.CSV, csv_settings=None):
        self.env = Env()
        self.profile = self.env.register(cmd(source, fmt), csv_settings=csv_settings)
        self.svc = MappingService(repository=self.env.repo, authority=self.env.auth,
                                  source_readers=self.env.readers)
        self.ctx = self.env.ctx
        self.identity = self.profile.identity
        for action in (Action.SUBMIT_MAPPING, Action.READ_MAPPING, Action.CONFIRM_MAPPING,
                       Action.AUTHORIZE_INGESTION, Action.EXECUTE_ANALYSIS):
            self.allow(action)

    def allow(self, action, actor=None):
        actor = actor or self.ctx
        self.env.policy.allow(actor.actor_ref, actor.actor_kind, action, self.identity)

    def deny(self, action):
        self.env.policy.deny(self.ctx.actor_ref, self.ctx.actor_kind, action, self.identity)

    def submit(self, m=None, context=None):
        return self.svc.submit_mapping(SubmitMappingCommand(dataset=self.identity,
            mapping=m or mapping(self.profile)), context=context or self.ctx)

    def review(self, draft, context=None, get=False):
        method = self.svc.get_mapping_document if get else self.svc.propose_mapping
        return method(self.identity.dataset_id, draft.mapping_document_ref, context=context or self.ctx)

    def confirm(self, draft, context=None):
        return self.svc.confirm_mapping(draft.revision, context=context or self.ctx)

    def grant(self, approval, context=None):
        return self.svc.request_ingestion_authorization(AuthorizeIngestionCommand(
            revision=approval.draft.revision, approval_ref=approval.approval_ref), context=context or self.ctx)


@pytest.fixture
def s():
    return Setup()


@pytest.mark.parametrize("fmt,source", [(SourceFormat.CSV,SOURCE),(SourceFormat.XES,XES)])
def test_workflow(fmt,source):
    s=Setup(source,fmt)
    d=s.submit(); v=s.review(d); assert v.draft==d and v.diagnostics.is_valid
    assert s.review(d,get=True)==v
    a=s.confirm(d); g=s.grant(a)
    assert a.draft==d and g.revision_fingerprint==d.revision_fingerprint
    assert a.approval_ref!=g.ingestion_authorization_ref
    b=s.env.auth.prepare_ingestion(CreateAnalysisCommand(revision=d.revision,
        approval_ref=a.approval_ref, ingestion_authorization_ref=g.ingestion_authorization_ref),context=s.ctx)
    result=IngestionService(approval_reader=b, authorizer=b, source_readers=s.env.readers).ingest(
        b.source_bytes,b.confirmed_mapping(),authorization_ref=g.ingestion_authorization_ref,
        quality_report_ref="quality-test")
    assert result.is_successful
    assert revision_fingerprint(b.confirmed_bytes)==d.revision_fingerprint
    assert s.review(d,get=True).mapping.approval.status.value=="proposed"


def test_idempotent_submission(s):
    d=s.submit(); assert s.submit()==d


def test_concurrent_idempotent_submission(s):
    with ThreadPoolExecutor(max_workers=8) as pool:
        drafts=list(pool.map(lambda _:s.submit(),range(16)))
    assert all(d==drafts[0] for d in drafts)


def test_revision_collision(s):
    d=s.submit(); fail(Code.MAPPING_REVISION_MISMATCH,s.submit,mapping(s.profile,case_notion="other"))
    assert s.review(d).mapping.case_notion=="order"


def test_new_revision_preserves_old(s):
    a=s.submit(); b=s.submit(mapping(s.profile,2,case_notion="other"))
    assert a.mapping_document_ref!=b.mapping_document_ref
    assert s.review(a).mapping.case_notion=="order"
    assert s.review(b).mapping.case_notion=="other"
    approval=s.confirm(a)
    fail(Code.APPROVAL_INVALID,s.svc.request_ingestion_authorization,
        AuthorizeIngestionCommand(revision=b.revision,approval_ref=approval.approval_ref),context=s.ctx)


@pytest.mark.parametrize("field",["case_id","activity","timestamp"])
def test_required_selector_missing(s,field):
    p=mapping(s.profile).to_contract_dict();p["field_mapping"][field]["name"]="SECRET_MISSING"
    d=s.submit(EventLogMapping.model_validate(p))
    e=fail(Code.INVALID_MAPPING,s.review,d)
    assert e.details[0].diagnostic_code=="SOURCE_SELECTOR_UNAVAILABLE"
    assert "SECRET_MISSING" not in repr(e.details)
    fail(Code.INVALID_MAPPING,s.confirm,d)


def test_optional_selector_warning(s):
    p=mapping(s.profile).to_contract_dict();p["field_mapping"]["resource_id"]={"scope":"csv_column","name":"missing"}
    d=s.submit(EventLogMapping.model_validate(p)); v=s.review(d)
    assert v.diagnostics.is_valid and len(v.diagnostics.warnings)==1
    assert v.diagnostics.warnings[0].code=="SOURCE_SELECTOR_UNAVAILABLE"
    assert s.confirm(d).draft==d


def test_xes_missing_scoped_selector():
    s=Setup(XES,SourceFormat.XES)
    p=mapping(s.profile).to_contract_dict();p["field_mapping"]["timestamp"]["name"]="concept:name-missing"
    d=s.submit(EventLogMapping.model_validate(p));fail(Code.INVALID_MAPPING,s.review,d)


def test_explicit_csv_configuration():
    s=Setup(SOURCE.replace(b",",b";"),csv_settings=settings(delimiter=";"))
    p=mapping(s.profile).to_contract_dict();p["transformations"]["csv"]["delimiter"]=";"
    assert s.review(s.submit(EventLogMapping.model_validate(p))).diagnostics.is_valid
    fail(Code.SOURCE_PROFILE_INVALID,s.submit)


@pytest.mark.parametrize("method",["submit","confirm","grant"])
def test_profile_configuration_guard(s,method):
    p=mapping(s.profile).to_contract_dict();p["transformations"]["csv"]["encoding"]="ascii"
    m=EventLogMapping.model_validate(p)
    if method=="submit":
        fail(Code.SOURCE_PROFILE_INVALID,s.submit,m);return
    # Model a record inserted through a trusted low-level repository API.
    snap=prepare_mapping_snapshot(SubmitMappingCommand(dataset=s.identity,mapping=m),
        stored_dataset=s.identity,stored_format=s.profile.source_format)
    s.env.repo.save_mapping(MappingRecord(document_ref="direct",snapshot=snap))
    if method=="confirm":
        fail(Code.SOURCE_PROFILE_INVALID,s.svc.confirm_mapping,snap.revision,context=s.ctx)
    else:
        fail(Code.SOURCE_PROFILE_INVALID,s.svc.request_ingestion_authorization,
            AuthorizeIngestionCommand(revision=snap.revision,approval_ref="fake"),context=s.ctx)


@pytest.mark.parametrize("field,value",[("input_sha256","0"*64),("approval",{"status":"proposed","approval_ref":"forged"})])
def test_bad_mapping_submission(s,field,value):
    p=mapping(s.profile).to_contract_dict();p[field]=value
    fail(Code.DATASET_ID_MISMATCH if field=="input_sha256" else Code.INVALID_MAPPING,
         s.submit,EventLogMapping.model_validate(p))


@pytest.mark.parametrize("action",[Action.SUBMIT_MAPPING,Action.READ_MAPPING,Action.CONFIRM_MAPPING,Action.AUTHORIZE_INGESTION,Action.EXECUTE_ANALYSIS])
def test_permissions(s,action):
    d=s.submit();a=s.confirm(d);s.deny(action)
    if action==Action.SUBMIT_MAPPING: fail(Code.AUTHORIZATION_DENIED,s.submit)
    elif action==Action.READ_MAPPING:
        fail(Code.MAPPING_DOCUMENT_NOT_FOUND,s.review,d);fail(Code.AUTHORIZATION_DENIED,s.confirm,d)
    elif action==Action.CONFIRM_MAPPING: fail(Code.AUTHORIZATION_DENIED,s.confirm,d)
    else: fail(Code.AUTHORIZATION_DENIED,s.grant,a)


def test_other_actor_denied(s):
    d=s.submit();fail(Code.MAPPING_DOCUMENT_NOT_FOUND,s.review,d,s.env.other)


def test_authorized_other_actor_can_review(s):
    d=s.submit();s.allow(Action.READ_MAPPING,s.env.other)
    assert s.review(d,s.env.other).draft==d


@pytest.mark.parametrize("kind",["agent","service"])
def test_nonhuman_can_propose_not_confirm(s,kind):
    actor=replace(s.ctx,actor_ref=kind,actor_kind=kind,authentication_ref=kind+"-session")
    s.env.ids.provision(Session(actor_ref=kind,actor_kind=kind,authentication_ref=actor.authentication_ref,expires_at=NOW+timedelta(hours=1)))
    for a in (Action.SUBMIT_MAPPING,Action.READ_MAPPING,Action.CONFIRM_MAPPING,Action.AUTHORIZE_INGESTION,Action.EXECUTE_ANALYSIS):s.allow(a,actor)
    d=s.submit(context=actor);assert s.review(d,actor).draft==d
    fail(Code.AUTHORIZATION_DENIED,s.confirm,d,actor)
    fail(Code.AUTHORIZATION_DENIED,s.grant,s.confirm(d),actor)


def test_cross_dataset_reference(s):
    d=s.submit();p=s.env.register(cmd(SOURCE));s.env.policy.allow("alice","human",Action.READ_MAPPING,p.identity)
    fail(Code.MAPPING_DOCUMENT_NOT_FOUND,s.svc.propose_mapping,p.identity.dataset_id,d.mapping_document_ref,context=s.ctx)


@pytest.mark.parametrize("dataset_id,ref",[("missing","fake"),("","fake"),(None,"fake"),("x",None)])
def test_unknown_document(s,dataset_id,ref):
    fail(Code.MAPPING_DOCUMENT_NOT_FOUND,s.svc.get_mapping_document,dataset_id,ref,context=s.ctx)


def test_auth_before_locator(s):
    s.env.ids.revoke(s.ctx.authentication_ref)
    fail(Code.AUTHENTICATION_REQUIRED,s.svc.propose_mapping,"missing","fake",context=s.ctx)


def test_revoked_after_parsing(s):
    d=s.submit(); original=s.env.readers
    class Reader:
        def read(self,*args,**kwargs):
            result=original.read(*args,**kwargs);s.deny(Action.READ_MAPPING);return result
    s.svc._readers=Reader()
    fail(Code.MAPPING_DOCUMENT_NOT_FOUND,s.review,d)


def test_reader_exception_sanitized(s):
    d=s.submit()
    class Reader:
        def read(self,*args,**kwargs):raise RuntimeError("SECRET_PAYLOAD")
    s.svc._readers=Reader()
    e=fail(Code.INTERNAL_ERROR,s.review,d)
    assert "SECRET_PAYLOAD" not in str(e) and "SECRET_PAYLOAD" not in repr(e.details)


def test_fresh_view_not_mutable_repository(s):
    d=s.submit();v=s.review(d)
    object.__setattr__(v.mapping,"case_notion","altered")
    assert s.review(d).mapping.case_notion=="order"


def test_instance_locator_limit_and_resubmission(s):
    d=s.submit();s.svc=MappingService(repository=s.env.repo,authority=s.env.auth,source_readers=s.env.readers)
    # Historical node ID retained; locator is now repository-backed.
    assert s.review(d).draft==d
    assert s.submit()==d


def test_confirmation_not_grant(s):
    d=s.submit();a=s.confirm(d)
    fail(Code.INGESTION_NOT_AUTHORIZED,s.env.auth.prepare_ingestion,
        CreateAnalysisCommand(revision=d.revision,approval_ref=a.approval_ref,ingestion_authorization_ref=a.approval_ref),context=s.ctx)


def test_v2_not_per_event_validation():
    s=Setup(b"case,activity,timestamp\n001,A,INVALID_TIME\n")
    d=s.submit();assert s.review(d).diagnostics.is_valid
    a=s.confirm(d);g=s.grant(a)
    b=s.env.auth.prepare_ingestion(CreateAnalysisCommand(revision=d.revision,
        approval_ref=a.approval_ref,ingestion_authorization_ref=g.ingestion_authorization_ref),context=s.ctx)
    result=IngestionService(approval_reader=b,authorizer=b,source_readers=s.env.readers).ingest(
        b.source_bytes,b.confirmed_mapping(),authorization_ref=g.ingestion_authorization_ref,
        quality_report_ref="quality-test")
    assert not result.is_successful


def test_invalid_reader_response(s):
    d=s.submit()
    class Reader:
        def read(self,*args,**kwargs):return True
    s.svc._readers=Reader()
    fail(Code.INTERNAL_ERROR,s.review,d)


def test_unreadable_source_response(s):
    from core.ingestion.source_reader import source_read_failure
    d=s.submit()
    class Reader:
        def read(self,*args,**kwargs):return source_read_failure("TEST_ERROR","SECRET_RAW")
    s.svc._readers=Reader()
    e=fail(Code.INVALID_SOURCE,s.review,d)
    assert "SECRET_RAW" not in repr(e.details)


def test_reader_wrong_source_identity(s):
    d=s.submit(); original=s.env.readers
    class Reader:
        def read(self,source,fmt,**kwargs):return original.read(SOURCE.replace(b",A,",b",C,"),fmt,**kwargs)
    s.svc._readers=Reader()
    fail(Code.ARTIFACT_INTEGRITY_ERROR,s.review,d)


def test_invalid_timestamp_rule(s):
    p=mapping(s.profile).to_contract_dict();p["transformations"]["timestamp_format"]="unsupported"
    d=s.submit(EventLogMapping.model_validate(p))
    fail(Code.INVALID_MAPPING,s.review,d);fail(Code.INVALID_MAPPING,s.confirm,d)


def test_repeated_confirmation_preserves_proposal(s):
    d=s.submit();a=s.confirm(d);b=s.confirm(d)
    assert a.approval_ref!=b.approval_ref and a.draft==b.draft==d
    assert s.review(d).mapping.approval.status.value=="proposed"


def test_revoked_approval_no_grant(s):
    a=s.confirm(s.submit());s.env.auth.revoke_approval(a.approval_ref)
    fail(Code.APPROVAL_INVALID,s.grant,a)


def test_forged_revision_confirmation(s):
    d=s.submit();fail(Code.MAPPING_REVISION_NOT_FOUND,s.svc.confirm_mapping,
        replace(d.revision,mapping_version=2),context=s.ctx)


def test_unauthorized_submit_does_not_store(s):
    s.deny(Action.SUBMIT_MAPPING);m=mapping(s.profile)
    fail(Code.AUTHORIZATION_DENIED,s.submit,m)
    snap=prepare_mapping_snapshot(SubmitMappingCommand(dataset=s.identity,mapping=m),
        stored_dataset=s.identity,stored_format=s.profile.source_format)
    fail(Code.MAPPING_REVISION_NOT_FOUND,s.env.repo.get_mapping,snap.revision)


def test_same_bytes_other_dataset_distinct_revision(s):
    d=s.submit();p=s.env.register(cmd(SOURCE));s.env.policy.allow("alice","human",Action.SUBMIT_MAPPING,p.identity)
    d2=s.svc.submit_mapping(SubmitMappingCommand(dataset=p.identity,mapping=mapping(p)),context=s.ctx)
    assert d2.revision.dataset!=d.revision.dataset and d2.mapping_document_ref!=d.mapping_document_ref
    assert d2.revision_fingerprint==d.revision_fingerprint
    fail(Code.MAPPING_DOCUMENT_NOT_FOUND,s.svc.get_mapping_document,p.identity.dataset_id,d2.mapping_document_ref,context=s.ctx)
