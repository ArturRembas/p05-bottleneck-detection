"""Repository conformance: storage invariants, not authentication or analysis."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
import hashlib

import pytest

from application.application_service_protocol import (
    AnalysisRef, ApplicationError, ApplicationErrorCode as Code, CommittedAnalysisRef,
    CreateAnalysisCommand, DatasetIdentity, DatasetProfileView, ProfileAttribute,
    SubmitMappingCommand,
)
from application.domain_validation import prepare_mapping_snapshot, profile_config_snapshot
from application.repository import (
    AnalysisSnapshot, ArtifactBlob, DatasetRecord, InMemoryArtifactRepository,
    MappingRecord, REQUIRED_ARTIFACT_ROLES,
)
from core.models.common import SourceFormat
from core.models.mapping import EventLogMapping

SOURCE = b"case,activity,timestamp\n001,A,2026-01-01T10:00:00Z\n"


def digest(value):
    return hashlib.sha256(value).hexdigest()


def dataset(name="dataset-1", content=SOURCE, fmt=SourceFormat.CSV):
    config = profile_config_snapshot(fmt)
    attributes = ((ProfileAttribute(scope="csv_column", name="case"),) if fmt == SourceFormat.CSV else
                  (ProfileAttribute(scope="xes_trace_attribute", name="concept:name"),
                   ProfileAttribute(scope="xes_event_attribute", name="concept:name")))
    return DatasetRecord(profile=DatasetProfileView(identity=DatasetIdentity(dataset_id=name, input_sha256=digest(content)),
            source_format=fmt, profile_ref=f"profile-{name}", profiling_config_ref=f"config-{name}", attributes=attributes),
        source_bytes=content, profiling_config=config, profiling_config_sha256=digest(config))


def mapping(record, version=1, ref=None, case_notion="order"):
    identity = record.profile.identity
    value = EventLogMapping.model_validate({
        "schema_version": "0.1.0", "input_sha256": identity.input_sha256,
        "source_format": "csv", "case_notion": case_notion,
        "mapping_id": "mapping-1", "mapping_version": version,
        "timestamp_semantics": "completion",
        "field_mapping": {field: {"scope": "csv_column", "name": name} for field,name in
                          [("case_id","case"),("activity","activity"),("timestamp","timestamp")]},
        "transformations": {"timestamp_format":"ISO8601", "identifier_policy":"preserve_string",
                            "null_policy":"empty_or_blank", "ordering":"timestamp_then_source_event_index",
                            "csv":{"encoding":"utf-8","delimiter":",","quotechar":"\"","header":True}},
        "approval":{"status":"proposed"},
    })
    snapshot = prepare_mapping_snapshot(SubmitMappingCommand(dataset=identity, mapping=value), stored_dataset=identity,
                                        stored_format=record.profile.source_format)
    return MappingRecord(document_ref=ref or f"doc-{identity.dataset_id}-{version}", snapshot=snapshot)


def analysis(record, name="analysis-1", revision="result-1"):
    return AnalysisSnapshot(ref=CommittedAnalysisRef(analysis_id=name, result_revision=revision),
        command=CreateAnalysisCommand(revision=record.snapshot.revision, approval_ref="fixture-approval",
                                      ingestion_authorization_ref="fixture-grant"),
        mapping_fingerprint=record.snapshot.fingerprint,
        artifacts=tuple(ArtifactBlob.from_bytes(role=role, artifact_ref=f"{name}-{role}", content=role.encode())
                        for role in sorted(REQUIRED_ARTIFACT_ROLES)))


def fail(code, fn, *args):
    with pytest.raises(ApplicationError) as caught:
        fn(*args)
    assert caught.value.code == code
    assert caught.value.details
    return caught.value


@pytest.fixture
def store():
    repo = InMemoryArtifactRepository()
    d = repo.save_dataset(dataset())
    m = repo.save_mapping(mapping(d))
    return repo, d, m


def test_source_roundtrip(store):
    repo,d,_ = store
    assert repo.get_dataset(d.profile.identity) == d
    assert repo.get_dataset(replace(d.profile.identity, input_sha256=d.profile.identity.input_sha256.upper())) == d


def test_same_bytes_distinct_datasets(store):
    repo,d,_ = store
    second = repo.save_dataset(dataset("other"))
    assert second.profile.identity != d.profile.identity
    assert second.source_bytes == d.source_bytes


def test_xes_scoped_attributes():
    repo=InMemoryArtifactRepository()
    d=repo.save_dataset(dataset(fmt=SourceFormat.XES))
    assert len(repo.get_dataset(d.profile.identity).profile.attributes)==2


@pytest.mark.parametrize("variant", ["same", "changed", "profile-ref"])
def test_dataset_collision(store,variant):
    repo,d,_=store
    candidate = {"same":d, "changed":dataset(content=SOURCE+b"x"),
                 "profile-ref":replace(dataset("other"),profile=replace(dataset("other").profile, profile_ref=d.profile.profile_ref))}[variant]
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.save_dataset,candidate)
    assert repo.get_dataset(d.profile.identity)==d


@pytest.mark.parametrize("field,value", [("source_bytes",b"wrong"),("source_bytes",bytearray(SOURCE)),
    ("profiling_config",b"{}"),("profiling_config_sha256","0"*64),("profiling_config",bytearray(b"{}"))])
def test_invalid_dataset_storage(field,value):
    repo=InMemoryArtifactRepository(); d=dataset()
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.save_dataset,replace(d,**{field:value}))
    fail(Code.DATASET_NOT_FOUND,repo.get_dataset,d.profile.identity)


@pytest.mark.parametrize("config", [b"{}",b"[]",b"null",b'{"version":"invalid","source_format":"csv","csv":{"encoding":"utf-8","delimiter":",","quotechar":"\\\"","header":true}}',b"\xff"])
def test_config_not_just_a_checksum(config):
    repo=InMemoryArtifactRepository(); d=dataset()
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.save_dataset,replace(d,profiling_config=config,profiling_config_sha256=digest(config)))


@pytest.mark.parametrize("field,value",[("profile_ref",""),("profiling_config_ref",None),
    ("attributes",[]),("attributes",(ProfileAttribute(scope="xes_event_attribute",name="x"),)),
    ("attributes",(ProfileAttribute(scope="csv_column",name=""),)),
    ("attributes",(ProfileAttribute(scope="csv_column",name="x"),)*2)])
def test_profile_shape(field,value):
    d=dataset(); repo=InMemoryArtifactRepository()
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.save_dataset,replace(d,profile=replace(d.profile,**{field:value})))


def test_dataset_wrong_hash(store):
    repo,d,_=store
    fail(Code.DATASET_ID_MISMATCH,repo.get_dataset,replace(d.profile.identity,input_sha256="0"*64))


def test_dataset_missing(store):
    repo,d,_=store
    fail(Code.DATASET_NOT_FOUND,repo.get_dataset,replace(d.profile.identity,dataset_id="missing"))


def test_mapping_replay_and_document_lookup(store):
    repo,d,m=store
    assert repo.save_mapping(m)==m
    assert repo.get_mapping(m.snapshot.revision)==m
    assert repo.get_mapping_document(d.profile.identity,m.document_ref)==m


def test_mapping_versions_immutable(store):
    repo,d,m=store
    second=repo.save_mapping(mapping(d,version=2,case_notion="production order"))
    assert repo.get_mapping(m.snapshot.revision)==m
    assert repo.get_mapping(second.snapshot.revision)==second


@pytest.mark.parametrize("variant",["changed-content","changed-ref"])
def test_mapping_revision_collision(store,variant):
    repo,d,m=store
    other=mapping(d,case_notion="new case notion") if variant=="changed-content" else replace(m,document_ref="new-ref")
    fail(Code.MAPPING_REVISION_MISMATCH,repo.save_mapping,other)
    assert repo.get_mapping(m.snapshot.revision)==m


def test_document_ref_collision(store):
    repo,d,m=store
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.save_mapping,mapping(d,version=2,ref=m.document_ref))
    fail(Code.MAPPING_REVISION_NOT_FOUND,repo.get_mapping,replace(m.snapshot.revision,mapping_version=2))


def test_no_cross_dataset_document_resolution(store):
    repo,d,m=store
    second=repo.save_dataset(dataset("other"))
    fail(Code.MAPPING_DOCUMENT_NOT_FOUND,repo.get_mapping_document,second.profile.identity,m.document_ref)
    # Same mapping ID/version can exist on a different dataset; exact source binding remains required.
    other=repo.save_mapping(mapping(second))
    assert repo.get_mapping(other.snapshot.revision)==other


@pytest.mark.parametrize("field,value",[("fingerprint","0"*64),("fingerprint_version","v2"),("content",b"{}"),("content",bytearray(b"{}"))])
def test_mapping_snapshot_integrity(store,field,value):
    repo,d,m=store
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.save_mapping,replace(m,snapshot=replace(m.snapshot,**{field:value})))
    assert repo.get_mapping(m.snapshot.revision)==m


def test_mapping_reject_revision_content_mismatch(store):
    repo,d,m=store
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.save_mapping,replace(m,snapshot=replace(m.snapshot,revision=replace(m.snapshot.revision,mapping_version=2))))


def test_mapping_reject_embedded_approval(store):
    repo,d,m=store
    # Invalid client-supplied approval cannot be admitted as a stored proposal.
    import json
    payload=json.loads(m.snapshot.content); payload["approval"]["actor_ref"]="untrusted"
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.save_mapping,replace(m,snapshot=replace(m.snapshot,content=json.dumps(payload).encode())))


def test_mapping_missing_dataset():
    repo=InMemoryArtifactRepository()
    fail(Code.DATASET_NOT_FOUND,repo.save_mapping,mapping(dataset()))


def test_analysis_commit_and_lookup(store):
    repo,_,m=store; a=analysis(m)
    ref=AnalysisRef(analysis_id=a.ref.analysis_id)
    fail(Code.ANALYSIS_NOT_FOUND,repo.get_analysis,ref)
    assert repo.commit_analysis(a)==a
    assert repo.get_analysis(ref)==a
    assert repo.get_analysis(replace(ref,result_revision=a.ref.result_revision))==a
    assert repo.get_artifact(ref,a.artifacts[0].artifact_ref)==a.artifacts[0]


@pytest.mark.parametrize("variant",["missing-role","duplicate-role","duplicate-ref","bad-hash","mutable-bytes","empty-content","mutable-inventory","bad-fingerprint","same-approval-grant"])
def test_invalid_analysis_atomicity(store,variant):
    repo,_,m=store; a=analysis(m); first,*rest=a.artifacts
    changes={"missing-role":dict(artifacts=tuple(rest)),"duplicate-role":dict(artifacts=a.artifacts+(replace(first,artifact_ref="new"),)),
        "duplicate-ref":dict(artifacts=a.artifacts+(replace(first,role="new"),)),
        "bad-hash":dict(artifacts=(replace(first,sha256="0"*64),*rest)),
        "mutable-bytes":dict(artifacts=(replace(first,content=bytearray(first.content)),*rest)),
        "empty-content":dict(artifacts=(replace(first,content=b"",sha256=digest(b"")),*rest)),
        "mutable-inventory":dict(artifacts=list(a.artifacts)),"bad-fingerprint":dict(mapping_fingerprint="0"*64),
        "same-approval-grant":dict(command=replace(a.command,ingestion_authorization_ref=a.command.approval_ref))}[variant]
    fail(Code.INGESTION_NOT_AUTHORIZED if variant=="same-approval-grant" else Code.ARTIFACT_INTEGRITY_ERROR,
         repo.commit_analysis,replace(a,**changes))
    fail(Code.ANALYSIS_NOT_FOUND,repo.get_analysis,AnalysisRef(analysis_id=a.ref.analysis_id))
    assert repo.commit_analysis(a)==a


def test_analysis_requires_known_mapping(store):
    repo,_,m=store; a=analysis(m)
    fail(Code.MAPPING_REVISION_NOT_FOUND,repo.commit_analysis,replace(a,command=replace(a.command,revision=replace(m.snapshot.revision,mapping_version=2))))


@pytest.mark.parametrize("revision",["result-1","result-2"])
def test_analysis_never_overwrites(store,revision):
    repo,_,m=store; a=repo.commit_analysis(analysis(m))
    fail(Code.RESULT_REVISION_MISMATCH,repo.commit_analysis,analysis(m,revision=revision))
    assert repo.get_analysis(AnalysisRef(analysis_id=a.ref.analysis_id))==a


def test_exact_result_revision_and_scoped_artifact(store):
    repo,_,m=store; a=repo.commit_analysis(analysis(m)); b=repo.commit_analysis(analysis(m,name="analysis-2"))
    fail(Code.RESULT_REVISION_MISMATCH,repo.get_analysis,AnalysisRef(analysis_id=a.ref.analysis_id,result_revision="other"))
    fail(Code.EVIDENCE_NOT_FOUND,repo.get_artifact,AnalysisRef(analysis_id=a.ref.analysis_id),b.artifacts[0].artifact_ref)


def test_frozen_records(store):
    repo,d,m=store; a=repo.commit_analysis(analysis(m))
    for value,field in [(d,"source_bytes"),(d.profile,"profile_ref"),(m.snapshot,"content"),(a,"artifacts"),(a.artifacts[0],"content")]:
        with pytest.raises(FrozenInstanceError):
            setattr(value,field,None)


def test_concurrent_commit_one_winner(store):
    repo,_,m=store
    def submit(i):
        try:
            repo.commit_analysis(analysis(m,revision=f"result-{i}")); return True
        except ApplicationError as exc:
            assert exc.code==Code.RESULT_REVISION_MISMATCH; return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(submit,range(16)))==1
    assert repo.get_analysis(AnalysisRef(analysis_id="analysis-1")).ref.result_revision.startswith("result-")


def test_concurrent_mapping_conflict_one_winner(store):
    repo,d,_=store
    def submit(i):
        try:
            repo.save_mapping(mapping(d,version=2,case_notion=f"case-{i}")); return True
        except ApplicationError as exc:
            assert exc.code==Code.MAPPING_REVISION_MISMATCH; return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(submit,range(16)))==1


def test_storage_is_not_authorization(store):
    repo,_,m=store
    # Explicitly demonstrates the trust boundary: fake fixture references are
    # storable by trusted internal code, NOT proof of a real approval or grant.
    assert repo.commit_analysis(analysis(m)).command.approval_ref=="fixture-approval"


def test_read_rechecks_source_integrity(store):
    repo,d,_=store
    repo._datasets[d.profile.identity.dataset_id]=replace(d,source_bytes=b"modified")
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.get_dataset,d.profile.identity)


def test_read_rechecks_mapping_integrity(store):
    repo,_,m=store
    key=next(iter(repo._mappings))
    repo._mappings[key]=replace(m,snapshot=replace(m.snapshot,fingerprint="0"*64))
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.get_mapping,m.snapshot.revision)


def test_read_rechecks_result_integrity(store):
    repo,_,m=store; a=repo.commit_analysis(analysis(m))
    repo._analyses[a.ref.analysis_id]=replace(a,artifacts=(replace(a.artifacts[0],content=b"modified"),*a.artifacts[1:]))
    fail(Code.ARTIFACT_INTEGRITY_ERROR,repo.get_analysis,AnalysisRef(analysis_id=a.ref.analysis_id))


def test_result_artifact_references_are_revision_local(store):
    repo,_,m=store; a=repo.commit_analysis(analysis(m)); b=analysis(m,name="other")
    # The same opaque artifact reference can exist in two independent results;
    # it is resolved only relative to the selected analysis/revision.
    b=replace(b,artifacts=(replace(b.artifacts[0],artifact_ref=a.artifacts[0].artifact_ref),*b.artifacts[1:]))
    repo.commit_analysis(b)
    assert repo.get_artifact(AnalysisRef(analysis_id="other"),a.artifacts[0].artifact_ref)==b.artifacts[0]
