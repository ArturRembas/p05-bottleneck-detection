"""Deterministic interleavings for supported local publication/read decisions."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from datetime import timedelta

import pytest

from application import analysis_service, result_query_service
from application.application_service_protocol import ApplicationError, ApplicationErrorCode as Code
from application.authorization import Action
from test_application_dataset import NOW, cmd, fail
from test_application_mapping import SOURCE
from test_application_runtime import setup, prepare
from test_application_facade import ref


def prepared_runtime():
    runtime, ctx = setup(owner_provisioning=True)
    profile = runtime.service.register_dataset(cmd(SOURCE), context=ctx)
    _, command = prepare(runtime, ctx, profile)
    return runtime, ctx, profile, command


def revocation(runtime, ctx, profile, command, target):
    admin = runtime.administration
    if target == "session":
        return admin._identities._lock, lambda: admin.revoke_session(ctx.authentication_ref), Code.AUTHENTICATION_REQUIRED
    if target == "approval":
        return admin._authority._lock, lambda: admin.revoke_approval(command.approval_ref), Code.APPROVAL_INVALID
    if target == "grant":
        return admin._authority._lock, lambda: admin.revoke_grant(command.ingestion_authorization_ref), Code.INGESTION_NOT_AUTHORIZED
    action = Action.READ_ANALYSIS if target == "read_acl" else Action.EXECUTE_ANALYSIS
    return admin._policy._lock, lambda: admin.deny(ctx.actor_ref, ctx.actor_kind, action, profile.identity), Code.AUTHORIZATION_DENIED


TARGETS = ("session", "approval", "grant", "execute_acl", "read_acl")


@pytest.mark.parametrize("target", TARGETS)
def test_revocation_completed_before_publication(target, monkeypatch):
    r, ctx, p, c = prepared_runtime()
    a = r.administration
    lock, revoke, code = revocation(r, ctx, p, c, target)
    original = a._authority.commit_authorized_analysis
    def before(snapshot, **kwargs):
        # A distinct administrator thread finishes before the boundary.
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(revoke_outside_decision, lock, revoke).result(timeout=5)
        return original(snapshot, **kwargs)
    monkeypatch.setattr(a._authority, "commit_authorized_analysis", before)
    fail(code, r.service.create_analysis, c, context=ctx)
    assert not a._repository._analyses
    assert r.service._analysis.failed_attempts()[-1].stage == "publication"


def revoke_outside_decision(lock, revoke):
    # No other worker is active here. A lock held across the expensive work
    # would make an ordinary revocation wait; fail promptly instead of hanging.
    assert lock.acquire(blocking=False), "Mutation lock held outside decision boundary"
    lock.release()
    revoke()


def start_revoker(pool, lock, revoke):
    """Observe the lock in another thread, then attempt the real mutation."""
    observed = Event()
    finished = Event()
    def task():
        acquired = lock.acquire(blocking=False)
        if acquired:
            lock.release()
        observed.set()
        try:
            assert not acquired, "Relevant mutation lock was not held"
            revoke()
        finally:
            finished.set()
    future = pool.submit(task)
    assert observed.wait(timeout=5), "Administrator did not reach the lock"
    assert not finished.is_set(), "Mutation finished inside decision boundary"
    return future


@pytest.mark.parametrize("target", TARGETS)
def test_concurrent_revocation_serialized_after_commit(target, monkeypatch):
    r, ctx, p, c = prepared_runtime()
    a = r.administration
    lock, revoke, code = revocation(r, ctx, p, c, target)
    repo = a._repository
    original = repo.commit_analysis
    futures = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        def at_commit(snapshot):
            futures.append(start_revoker(pool, lock, revoke))
            stored = original(snapshot)
            assert not futures[0].done()
            return stored
        monkeypatch.setattr(repo, "commit_analysis", at_commit)
        result = r.service.create_analysis(c, context=ctx)
        assert len(futures) == 1
        futures[0].result(timeout=5)
    assert repo.get_analysis(ref(result)).ref == result.metadata.ref
    # The committed historical result remains. A new execution is denied.
    fail(code, r.service.create_analysis, c, context=ctx)


def test_same_thread_reentrant_revocation_rejected(monkeypatch):
    # Reproduce the original P07 seam, now fail closed rather than publish.
    r, ctx, p, c = prepared_runtime()
    a = r.administration
    original = a._repository.commit_analysis
    def bad_callback(snapshot):
        a.revoke_session(ctx.authentication_ref)
        return original(snapshot)
    monkeypatch.setattr(a._repository, "commit_analysis", bad_callback)
    fail(Code.AUTHORIZATION_CHECK_FAILED, r.service.create_analysis, c, context=ctx)
    assert not a._repository._analyses
    # No lock or mutation guard is left active after a failed commit.
    a.revoke_session(ctx.authentication_ref)
    fail(Code.AUTHENTICATION_REQUIRED, r.service.create_analysis, c, context=ctx)


def test_revocation_can_complete_during_mining(monkeypatch):
    r, ctx, p, c = prepared_runtime()
    a = r.administration
    original = analysis_service.run_mining
    def mining(*args, **kwargs):
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(revoke_outside_decision, a._authority._lock,
                        lambda: a.revoke_grant(c.ingestion_authorization_ref)).result(timeout=5)
        return original(*args, **kwargs)
    monkeypatch.setattr(analysis_service, "run_mining", mining)
    fail(Code.INGESTION_NOT_AUTHORIZED, r.service.create_analysis, c, context=ctx)
    assert not a._repository._analyses


def test_grant_expiry_before_decision(monkeypatch):
    r, ctx, p, c = prepared_runtime()
    a = r.administration
    original = a._authority.commit_authorized_analysis
    def before(snapshot, **kwargs):
        a._authority._clock = lambda: NOW + timedelta(minutes=16)
        return original(snapshot, **kwargs)
    monkeypatch.setattr(a._authority, "commit_authorized_analysis", before)
    fail(Code.INGESTION_NOT_AUTHORIZED, r.service.create_analysis, c, context=ctx)
    assert not a._repository._analyses


@pytest.mark.parametrize("target,code", [
    ("session", Code.AUTHENTICATION_REQUIRED),
    ("read", Code.ANALYSIS_NOT_FOUND),
    ("evidence", Code.AUTHORIZATION_DENIED),
])
def test_query_revocation_before_final_decision(target, code, monkeypatch):
    r, ctx, p, c = prepared_runtime()
    result = r.service.create_analysis(c, context=ctx)
    a = r.administration
    original = result_query_service._restore
    def restore(*args):
        data = original(*args)
        if target == "session":
            lock = a._identities._lock
            revoke = lambda: a.revoke_session(ctx.authentication_ref)
        else:
            lock = a._policy._lock
            action = Action.READ_ANALYSIS if target == "read" else Action.READ_EVIDENCE
            revoke = lambda: a.deny(ctx.actor_ref, ctx.actor_kind, action, p.identity)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(revoke_outside_decision, lock, revoke).result(timeout=5)
        return data
    monkeypatch.setattr(result_query_service, "_restore", restore)
    fail(code, r.service.get_evidence, ref(result), result.evidence[0].evidence_id, context=ctx)


def test_query_permissions_share_final_decision(monkeypatch):
    r, ctx, p, c = prepared_runtime()
    result = r.service.create_analysis(c, context=ctx)
    a = r.administration
    policy = a._policy
    original = policy.permits
    futures = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        def permits(session, action, dataset):
            if action is Action.READ_EVIDENCE and a._authority._decision_active:
                futures.append(start_revoker(pool, policy._lock, lambda: a.deny(
                    ctx.actor_ref, ctx.actor_kind, Action.READ_ANALYSIS, p.identity)))
            return original(session, action, dataset)
        monkeypatch.setattr(policy, "permits", permits)
        descriptor = r.service.get_evidence(ref(result), result.evidence[0].evidence_id, context=ctx)
        assert descriptor == result.evidence[0]
        assert len(futures) == 1
        futures[0].result(timeout=5)
    fail(Code.ANALYSIS_NOT_FOUND, r.service.get_analysis, ref(result), context=ctx)


def test_unknown_provider_fails_closed_at_publication():
    r, ctx, p, c = prepared_runtime()
    a = r.administration
    original = a._authority._identities
    class Proxy:
        def resolve(self, authentication_ref):
            return original.resolve(authentication_ref)
    a._authority._identities = Proxy()
    fail(Code.AUTHORIZATION_CHECK_FAILED, r.service.create_analysis, c, context=ctx)
    assert not a._repository._analyses


def test_unknown_provider_fails_closed_at_query():
    r, ctx, p, c = prepared_runtime()
    result = r.service.create_analysis(c, context=ctx)
    a = r.administration
    original = a._authority._policy
    class Proxy:
        def permits(self, *args):
            return original.permits(*args)
    a._authority._policy = Proxy()
    fail(Code.AUTHORIZATION_CHECK_FAILED, r.service.get_analysis_report, ref(result), context=ctx)


def test_publication_requires_authority_repository_identity():
    r, ctx, p, c = prepared_runtime()
    a = r.administration
    from application.repository import InMemoryArtifactRepository
    other = InMemoryArtifactRepository()
    with pytest.raises(ApplicationError) as caught:
        with a._authority.coordinated_decision(repository=other):
            pytest.fail("Mismatched repository accepted")
    assert caught.value.code == Code.AUTHORIZATION_CHECK_FAILED
