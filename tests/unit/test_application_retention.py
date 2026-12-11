"""Bounded retained state: capacity errors must not publish partial records."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta

import pytest

from application.application_service_protocol import (
    AnalysisRef, ApplicationError, ApplicationErrorCode as Code,
    AuthorizeIngestionCommand, SubmitMappingCommand,
)
from application.authorization import Action
from application.repository import InMemoryArtifactRepository
from application.resource_limits import RetentionLimits
from test_application_repository import dataset, mapping as stored_mapping, analysis
from test_application_runtime import setup, add_actor, prepare
from test_application_dataset import cmd, NOW
from test_application_mapping import SOURCE, mapping
from test_application_facade import ref


def exhausted(fn, *args, **kwargs):
    with pytest.raises(ApplicationError) as err:
        fn(*args, **kwargs)
    assert err.value.code == Code.INTERNAL_ERROR
    assert err.value.message == "Runtime storage capacity exhausted."
    assert len(err.value.details) == 1
    assert err.value.details[0].diagnostic_code == "RESOURCE_CAPACITY_EXHAUSTED"


@pytest.mark.parametrize("value", [0, -1, True, 1.5, None])
def test_limits_require_positive_integer(value):
    with pytest.raises(ValueError):
        RetentionLimits(max_datasets=value)


def test_dataset_count():
    repo = InMemoryArtifactRepository(retention_limits=RetentionLimits(max_datasets=1))
    d = repo.save_dataset(dataset())
    before = repo._payload_bytes
    exhausted(repo.save_dataset, dataset("second"))
    assert repo.get_dataset(d.profile.identity) == d
    assert len(repo._datasets) == 1 and repo._payload_bytes == before


def test_mapping_count_idempotent_at_capacity():
    repo = InMemoryArtifactRepository(retention_limits=RetentionLimits(max_mappings=1))
    d = repo.save_dataset(dataset())
    m = repo.save_mapping(stored_mapping(d))
    before = repo._payload_bytes
    assert repo.save_mapping(m) == m
    exhausted(repo.save_mapping, stored_mapping(d, version=2))
    assert repo.get_mapping(m.snapshot.revision) == m
    assert len(repo._mappings) == 1 and repo._payload_bytes == before


def test_analysis_count_preserves_previous_snapshot():
    repo = InMemoryArtifactRepository(retention_limits=RetentionLimits(max_analyses=1))
    d = repo.save_dataset(dataset())
    m = repo.save_mapping(stored_mapping(d))
    a = repo.commit_analysis(analysis(m))
    before = repo._payload_bytes
    rejected = analysis(m, name="other")
    exhausted(repo.commit_analysis, rejected)
    assert repo.get_analysis(AnalysisRef(analysis_id=a.ref.analysis_id)) == a
    assert len(repo._analyses) == 1 and repo._payload_bytes == before


@pytest.mark.parametrize("stage", ["dataset", "mapping", "analysis"])
def test_payload_exact_limit(stage):
    d = dataset()
    m = stored_mapping(d)
    a = analysis(m)
    sizes = [len(d.source_bytes) + len(d.profiling_config), len(m.snapshot.content),
             sum(len(x.content) for x in a.artifacts)]
    index = ["dataset", "mapping", "analysis"].index(stage)
    total = sum(sizes[:index+1])
    for limit in [total - 1, total]:
        repo = InMemoryArtifactRepository(retention_limits=RetentionLimits(max_artifact_bytes=limit))
        writes = [(repo.save_dataset, d), (repo.save_mapping, m), (repo.commit_analysis, a)]
        for fn, value in writes[:index]:
            fn(value)
        fn, value = writes[index]
        if limit < total:
            exhausted(fn, value)
            assert repo._payload_bytes == sum(sizes[:index])
        else:
            assert fn(value) == value
            assert repo._payload_bytes == total
        assert [len(repo._datasets), len(repo._mappings), len(repo._analyses)] == [
            int(i < index or (i == index and limit == total)) for i in range(3)]


def test_concurrent_repository_capacity():
    d = dataset()
    size = len(d.source_bytes) + len(d.profiling_config)
    repo = InMemoryArtifactRepository(retention_limits=RetentionLimits(max_datasets=2,
                                                                       max_artifact_bytes=2*size))
    def attempt(i):
        try:
            repo.save_dataset(dataset(f"dataset-{i}"))
            return True
        except ApplicationError as error:
            assert error.details[0].diagnostic_code == "RESOURCE_CAPACITY_EXHAUSTED"
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(16))) == 2
    assert len(repo._datasets) == 2 and repo._payload_bytes == 2*size


def test_session_tombstone_counts_and_prevents_reuse():
    r, ctx = setup(retention_limits=RetentionLimits(max_sessions=1))
    r.administration.revoke_session(ctx.authentication_ref)
    exhausted(add_actor, r, "bob")
    with pytest.raises(ValueError):
        add_actor(r, ctx.actor_ref)
    assert r.administration._identities.resolve(ctx.authentication_ref) is None


def test_acl_duplicate_and_deny_reclaims_capacity():
    r, ctx = setup(retention_limits=RetentionLimits(max_permissions=1))
    a = r.administration
    a.allow(ctx.actor_ref, ctx.actor_kind, Action.REGISTER_DATASET, None)
    exhausted(a.allow, "bob", "human", Action.REGISTER_DATASET, None)
    a.deny(ctx.actor_ref, ctx.actor_kind, Action.REGISTER_DATASET, None)
    a.allow("bob", "human", Action.REGISTER_DATASET, None)
    assert len(a._policy._allowed) == 1


@pytest.mark.parametrize("limits", [RetentionLimits(max_permissions=8),
                                    RetentionLimits(max_artifact_bytes=1)])
def test_owner_capacity_failure_has_no_partial_acl(limits):
    r, ctx = setup(owner_provisioning=True, retention_limits=limits)
    a = r.administration
    before = a._policy._allowed.copy()
    exhausted(r.service.register_dataset, cmd(SOURCE), context=ctx)
    assert a._policy._allowed == before
    assert not a._repository._datasets
    assert a._repository._payload_bytes == 0


def test_approval_count_retains_revoked_record():
    r, ctx = setup(owner_provisioning=True, retention_limits=RetentionLimits(max_approvals=1))
    p = r.service.register_dataset(cmd(SOURCE), context=ctx)
    draft, c = prepare(r,ctx,p)
    a = r.administration._authority
    before = a._approval_bytes
    r.administration.revoke_approval(c.approval_ref)
    exhausted(r.service.confirm_mapping, draft.revision, context=ctx)
    assert len(a._approvals) == 1 and a._approval_bytes == before
    assert a._approvals[c.approval_ref].core_record.status == "revoked"


def test_approval_bytes_rejection():
    r, ctx = setup(owner_provisioning=True, retention_limits=RetentionLimits(max_approval_bytes=1))
    p = r.service.register_dataset(cmd(SOURCE), context=ctx)
    draft = r.service.submit_mapping(SubmitMappingCommand(dataset=p.identity, mapping=mapping(p)), context=ctx)
    exhausted(r.service.confirm_mapping, draft.revision, context=ctx)
    a = r.administration._authority
    assert not a._approvals and a._approval_bytes == 0


def test_grant_capacity_retains_revoked_record():
    r, ctx = setup(owner_provisioning=True, retention_limits=RetentionLimits(max_grants=1))
    p = r.service.register_dataset(cmd(SOURCE), context=ctx)
    draft, c = prepare(r,ctx,p)
    r.administration.revoke_grant(c.ingestion_authorization_ref)
    exhausted(r.service.request_ingestion_authorization,
              AuthorizeIngestionCommand(revision=draft.revision, approval_ref=c.approval_ref), context=ctx)
    a = r.administration._authority
    assert len(a._grants) == 1 and a._grants[c.ingestion_authorization_ref].revoked


def test_full_analysis_capacity_and_historical_query():
    r, ctx = setup(owner_provisioning=True, retention_limits=RetentionLimits(max_analyses=1))
    p = r.service.register_dataset(cmd(SOURCE), context=ctx)
    _, c = prepare(r,ctx,p)
    first = r.service.create_analysis(c, context=ctx)
    repo = r.administration._repository
    before = repo._payload_bytes
    exhausted(r.service.create_analysis, c, context=ctx)
    assert r.service.get_analysis_report(ref(first), context=ctx) == first
    assert len(repo._analyses) == 1 and repo._payload_bytes == before
