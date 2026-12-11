"""Structural profile tests against the original CSV/XES readers and authority."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json

import pytest

from application.application_service_protocol import (
    ActorContext, ApplicationError, ApplicationErrorCode as Code,
    DatasetIdentity, RegisterDatasetCommand,
)
from application.authorization import (
    Action, AuthorizationService, InMemoryAccessPolicy, InMemoryIdentityProvider, Session,
)
from application.dataset_service import DatasetService, require_profile_config
from application.repository import InMemoryArtifactRepository
from core.ingestion.csv_reader import CsvReader
from core.ingestion.source_reader import SourceReaderRegistry
from core.ingestion.xes_reader import XesReader
from core.models.common import SourceFormat
from core.models.mapping import CsvParsingSettings

NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)
CSV = b"case,activity,timestamp\n001,SECRET_VALUE,2026-01-01T10:00:00Z\n"
XES = b"""<log><trace><string key="concept:name" value="secret-case"/>
<event><string key="concept:name" value="secret-event"/><date key="time:timestamp" value="2026-01-01T10:00:00Z"/></event>
<event><string key="other:key" value="secret-other"/></event></trace></log>"""


def settings(encoding="utf-8", delimiter=",", quotechar='"'):
    return CsvParsingSettings(encoding=encoding, delimiter=delimiter, quotechar=quotechar, header=True)


def cmd(data=CSV, fmt=SourceFormat.CSV):
    return RegisterDatasetCommand(source_bytes=data, source_format=fmt)


def fail(code, fn, *args, **kwargs):
    with pytest.raises(ApplicationError) as caught:
        fn(*args, **kwargs)
    assert caught.value.code == code
    assert caught.value.details
    return caught.value


class Env:
    def __init__(self):
        self.repo = InMemoryArtifactRepository()
        self.ids = InMemoryIdentityProvider()
        self.policy = InMemoryAccessPolicy()
        self.readers = SourceReaderRegistry({SourceFormat.CSV: CsvReader(), SourceFormat.XES: XesReader()})
        self.auth = AuthorizationService(repository=self.repo, identities=self.ids,
            policy=self.policy, source_readers=self.readers, clock=lambda: NOW)
        self.ctx = self.actor("alice")
        self.other = self.actor("bob")
        self.policy.allow("alice", "human", Action.REGISTER_DATASET, None)

    def actor(self, name):
        self.ids.provision(Session(actor_ref=name, actor_kind="human",
            authentication_ref=name+"-session", expires_at=NOW+timedelta(hours=1)))
        return ActorContext(actor_ref=name, actor_kind="human",
            authentication_ref=name+"-session", request_id="req")

    def svc(self, **kwargs):
        return DatasetService(repository=self.repo, authority=self.auth,
            source_readers=kwargs.pop("source_readers", self.readers), **kwargs)

    def register(self, command=None, **kwargs):
        return self.svc().register_with_settings(command or cmd(), context=self.ctx, **kwargs)


@pytest.fixture
def env():
    return Env()


def attrs(profile):
    return [(a.scope,a.name) for a in profile.attributes]


def test_default_csv_profile(env):
    p = env.svc().register_dataset(cmd(), context=env.ctx)
    assert attrs(p)==[("csv_column",n) for n in ("case","activity","timestamp")]
    assert p.identity.input_sha256==hashlib.sha256(CSV).hexdigest()
    assert "SECRET_VALUE" not in repr(p)
    r=env.repo.get_dataset(p.identity)
    assert r.source_bytes==CSV
    assert p.profiling_config_ref=="profile-config-sha256:"+hashlib.sha256(r.profiling_config).hexdigest()
    assert json.loads(r.profiling_config)["csv"]==dict(encoding="utf-8",delimiter=",",quotechar='"',header=True)


@pytest.mark.parametrize("encoding",["utf-8","utf-8-sig","ascii","iso-8859-1","cp1252","utf-16","utf-16-le","utf-16-be"])
def test_explicit_encodings(env,encoding):
    b="case;activity;timestamp\n001;A;2026-01-01T10:00:00Z\n".encode(encoding)
    p=env.register(cmd(b),csv_settings=settings(encoding,";"))
    assert [a.name for a in p.attributes]==["case","activity","timestamp"]
    assert p.identity.input_sha256==hashlib.sha256(b).hexdigest()


@pytest.mark.parametrize("delimiter",[",",";","\t","|"])
def test_delimiters(env,delimiter):
    b=f"case{delimiter}activity\n1{delimiter}A\n".encode()
    assert [a.name for a in env.register(cmd(b),csv_settings=settings(delimiter=delimiter)).attributes]==["case","activity"]


def test_quote_setting(env):
    p=env.register(cmd(b"case;'label;name'\n1;'a;b'\n"),csv_settings=settings(delimiter=";",quotechar="'"))
    assert [a.name for a in p.attributes]==["case","label;name"]


def test_xes_scoped_union(env):
    p=env.register(cmd(XES,SourceFormat.XES))
    assert attrs(p)==[("xes_trace_attribute","concept:name"),("xes_event_attribute","concept:name"),
                      ("xes_event_attribute","other:key"),("xes_event_attribute","time:timestamp")]
    assert "secret-" not in repr(p)


def test_xes_scope_only_observed_events(env):
    b=b'<log><trace><string key="empty-only" value="a"/></trace><trace><event><string key="seen" value="x"/></event></trace></log>'
    assert attrs(env.register(cmd(b,SourceFormat.XES)))==[("xes_event_attribute","seen")]


def test_two_registrations_do_not_alias(env):
    p,q=env.register(),env.register()
    assert p.identity.input_sha256==q.identity.input_sha256
    assert p.identity.dataset_id!=q.identity.dataset_id
    assert p.profile_ref!=q.profile_ref
    assert p.profiling_config_ref==q.profiling_config_ref


def test_reprofile_creates_new_identity(env):
    b=b"a;b\n1;2\n"
    p=env.register(cmd(b))
    q=env.register(cmd(b),csv_settings=settings(delimiter=";"))
    assert p.identity.input_sha256==q.identity.input_sha256
    assert p.identity.dataset_id!=q.identity.dataset_id
    assert p.profiling_config_ref!=q.profiling_config_ref
    assert attrs(p)!=attrs(q)


def test_config_guard(env):
    p=env.register()
    record=env.repo.get_dataset(p.identity)
    require_profile_config(record,csv_settings=settings("UTF8"))
    fail(Code.SOURCE_PROFILE_INVALID,require_profile_config,record,csv_settings=settings(delimiter=";"))


def test_xes_config_guard(env):
    record=env.repo.get_dataset(env.register(cmd(XES,SourceFormat.XES)).identity)
    require_profile_config(record,csv_settings=None)
    fail(Code.SOURCE_PROFILE_INVALID,require_profile_config,record,csv_settings=settings())


@pytest.mark.parametrize("data,fmt",[
    (b"a,a\n1,2\n",SourceFormat.CSV),
    (b"a,b\n1\n",SourceFormat.CSV),
    (b"a,b\n",SourceFormat.CSV),
    (b"a,b\n1,\xff\n",SourceFormat.CSV),
    (b"\xef\xbb\xbfa,b\n1,2\n",SourceFormat.CSV),
    (b"a,b\n1,\x00\n",SourceFormat.CSV),
    (b'a,b\n1,"unclosed\n',SourceFormat.CSV),
    (b"<log/>",SourceFormat.XES),
    (b"<broken",SourceFormat.XES),
    (b"<notlog/>",SourceFormat.XES),
    (b'<log><global scope="event"/></log>',SourceFormat.XES),
])
def test_bad_sources_leave_no_record(env,data,fmt):
    fail(Code.SOURCE_PROFILE_INVALID,env.register,cmd(data,fmt))
    assert not env.repo._datasets


@pytest.mark.parametrize("command,code",[
    (cmd(b""),Code.EMPTY_FILE),
    (cmd(bytearray(b"a\n1\n")),Code.INVALID_SOURCE),
    (cmd(CSV,"csv"),Code.UNSUPPORTED_LOG_FORMAT),
])
def test_registration_validation(env,command,code):
    fail(code,env.register,command)
    assert not env.repo._datasets


def test_size_limit(env):
    fail(Code.FILE_TOO_LARGE,env.svc(max_source_bytes=2).register_dataset,cmd(),context=env.ctx)
    assert not env.repo._datasets


@pytest.mark.parametrize("data,fmt",[(CSV,SourceFormat.CSV),(XES,SourceFormat.XES)])
def test_profile_attribute_limit(env,data,fmt):
    fail(Code.SOURCE_PROFILE_INVALID,env.svc(max_profile_attributes=1).register_dataset,
         cmd(data,fmt),context=env.ctx)
    assert not env.repo._datasets


@pytest.mark.parametrize("configuration",[settings("rot13"),settings(delimiter='"')])
def test_bad_configuration(env,configuration):
    fail(Code.SOURCE_PROFILE_INVALID,env.register,cmd(),csv_settings=configuration)
    assert not env.repo._datasets


def test_csv_options_rejected_for_xes(env):
    fail(Code.SOURCE_PROFILE_INVALID,env.register,cmd(XES,SourceFormat.XES),csv_settings=settings())


def test_registration_requires_permission(env):
    fail(Code.AUTHORIZATION_DENIED,env.svc().register_dataset,cmd(),context=env.other)
    assert not env.repo._datasets


def test_forged_context(env):
    fail(Code.AUTHENTICATION_REQUIRED,env.svc().register_dataset,cmd(),context=replace(env.ctx,actor_ref="bob"))
    assert not env.repo._datasets


def test_read_requires_explicit_permission(env):
    p=env.register()
    fail(Code.AUTHORIZATION_DENIED,env.svc().get_dataset_profile,p.identity,context=env.ctx)
    env.policy.allow("alice","human",Action.READ_PROFILE,p.identity)
    assert env.svc().get_dataset_profile(p.identity,context=env.ctx)==p
    fail(Code.AUTHORIZATION_DENIED,env.svc().get_dataset_profile,p.identity,context=env.other)
    env.policy.deny("alice","human",Action.READ_PROFILE,p.identity)
    fail(Code.AUTHORIZATION_DENIED,env.svc().get_dataset_profile,p.identity,context=env.ctx)


def test_equal_bytes_do_not_share_access(env):
    p,q=env.register(),env.register()
    env.policy.allow("alice","human",Action.READ_PROFILE,p.identity)
    fail(Code.AUTHORIZATION_DENIED,env.svc().get_dataset_profile,q.identity,context=env.ctx)


def test_unknown_identity_checked_after_acl(env):
    ident=DatasetIdentity(dataset_id="unknown",input_sha256="a"*64)
    fail(Code.AUTHORIZATION_DENIED,env.svc().get_dataset_profile,ident,context=env.ctx)
    env.policy.allow("alice","human",Action.READ_PROFILE,ident)
    fail(Code.DATASET_NOT_FOUND,env.svc().get_dataset_profile,ident,context=env.ctx)


def test_profile_config_ref_tamper(env):
    p=env.register()
    record=env.repo.get_dataset(p.identity)
    env.repo._datasets[p.identity.dataset_id]=replace(record,profile=replace(p,profiling_config_ref="wrong"))
    env.policy.allow("alice","human",Action.READ_PROFILE,p.identity)
    fail(Code.ARTIFACT_INTEGRITY_ERROR,env.svc().get_dataset_profile,p.identity,context=env.ctx)


def test_recheck_before_save(env):
    class RevokingReader:
        def read(self,*args,**kwargs):
            result=env.readers.read(*args,**kwargs)
            env.ids.revoke(env.ctx.authentication_ref)
            return result
    fail(Code.AUTHENTICATION_REQUIRED,env.svc(source_readers=RevokingReader()).register_dataset,
         cmd(),context=env.ctx)
    assert not env.repo._datasets


def test_reader_exception_is_sanitized(env):
    class BrokenReader:
        def read(self,*args,**kwargs):
            raise RuntimeError("PRIVATE_SECRET")
    e=fail(Code.INTERNAL_ERROR,env.svc(source_readers=BrokenReader()).register_dataset,cmd(),context=env.ctx)
    assert "PRIVATE_SECRET" not in str(e) and "PRIVATE_SECRET" not in repr(e.details)
    assert not env.repo._datasets


def test_reader_invalid_return(env):
    class BrokenReader:
        def read(self,*args,**kwargs): return None
    fail(Code.INTERNAL_ERROR,env.svc(source_readers=BrokenReader()).register_dataset,cmd(),context=env.ctx)
    assert not env.repo._datasets


def test_inconsistent_reader_provenance(env):
    class BrokenReader:
        def read(self,*args,**kwargs): return env.readers.read(b"x\n1\n",SourceFormat.CSV,csv_settings=settings())
    fail(Code.ARTIFACT_INTEGRITY_ERROR,env.svc(source_readers=BrokenReader()).register_dataset,cmd(),context=env.ctx)
    assert not env.repo._datasets
