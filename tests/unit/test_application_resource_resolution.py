"""Security regressions for minimal resolution and repository-backed mapping reads."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest

from application.application_service_protocol import AnalysisRef, ApplicationErrorCode as Code, SubmitMappingCommand
from application.authorization import Action
from application.mapping_service import MappingService
from application import result_query_service as queries
from test_application_dataset import fail, NOW
from test_application_mapping import Setup, mapping, SOURCE
from test_application_results import setup, call, METHODS
from test_application_facade import runtime, prepare


def error_shape(error):
    return error.code, str(error), error.details


@pytest.mark.parametrize("operation", ["propose_mapping", "get_mapping_document"])
def test_mapping_denied_same_as_absent_without_loading(operation, monkeypatch):
    s = Setup()
    draft = s.submit()
    method = getattr(s.svc, operation)
    def forbidden(*args, **kwargs):
        pytest.fail("Unauthorized mapping query loaded source or mapping")
    monkeypatch.setattr(s.env.repo, "get_dataset", forbidden)
    monkeypatch.setattr(s.env.repo, "get_mapping_document", forbidden)
    monkeypatch.setattr(s.env.readers, "read", forbidden)
    denied = fail(Code.MAPPING_DOCUMENT_NOT_FOUND, method, s.identity.dataset_id,
                  draft.mapping_document_ref, context=s.env.other)
    absent = fail(Code.MAPPING_DOCUMENT_NOT_FOUND, method, "missing",
                  draft.mapping_document_ref, context=s.env.other)
    assert error_shape(denied) == error_shape(absent)


def test_authorized_mapping_missing_same_error():
    s = Setup()
    d = s.submit()
    missing = fail(Code.MAPPING_DOCUMENT_NOT_FOUND, s.svc.get_mapping_document,
                   s.identity.dataset_id, "missing", context=s.ctx)
    denied = fail(Code.MAPPING_DOCUMENT_NOT_FOUND, s.svc.get_mapping_document,
                  s.identity.dataset_id, d.mapping_document_ref, context=s.env.other)
    assert error_shape(missing) == error_shape(denied)


def test_repository_scope_resolution_does_not_load_content(monkeypatch):
    s, _, _, _, ref, _ = setup()
    def forbidden(*args, **kwargs):
        pytest.fail("Scope resolution validated full stored content")
    monkeypatch.setattr(s.env.repo, "get_dataset", forbidden)
    monkeypatch.setattr(s.env.repo, "get_analysis", forbidden)
    assert s.env.repo.resolve_dataset_identity(s.identity.dataset_id) == s.identity
    assert s.env.repo.resolve_analysis_dataset(ref.analysis_id) == s.identity


@pytest.mark.parametrize("method", METHODS)
def test_analysis_denied_same_as_absent_without_loading(method, monkeypatch):
    s, _, _, r, ref, q = setup()
    def forbidden(*args, **kwargs):
        pytest.fail("Unauthorized result query loaded full snapshot")
    monkeypatch.setattr(s.env.repo, "get_analysis", forbidden)
    monkeypatch.setattr(queries, "_restore", forbidden)
    denied = fail(Code.ANALYSIS_NOT_FOUND, call, q, method,
                  replace(ref, result_revision="wrong"), r, s.env.other)
    absent = fail(Code.ANALYSIS_NOT_FOUND, call, q, method,
                  AnalysisRef(analysis_id="missing"), r, s.env.other)
    assert error_shape(denied) == error_shape(absent)


def test_evidence_permission_checked_before_load(monkeypatch):
    s, _, _, r, ref, q = setup()
    s.deny(Action.READ_EVIDENCE)
    def forbidden(*args, **kwargs):
        pytest.fail("Evidence query loaded full snapshot before evidence ACL")
    monkeypatch.setattr(s.env.repo, "get_analysis", forbidden)
    fail(Code.AUTHORIZATION_DENIED, q.get_evidence, ref, r.evidence[0].evidence_id, context=s.ctx)


def test_shared_repository_second_facade_can_review():
    from application.application_service import ApplicationService
    env, svc = runtime()
    p, d, _ = prepare(env, svc)
    second = ApplicationService(repository=env.repo, identities=env.ids,
        policy=env.policy, source_readers=env.readers, clock=lambda: NOW)
    assert second.get_mapping_document(p.identity.dataset_id, d.mapping_document_ref,
                                      context=env.ctx).draft == d
    fail(Code.MAPPING_DOCUMENT_NOT_FOUND, second.get_mapping_document,
         p.identity.dataset_id, d.mapping_document_ref, context=env.other)


def test_concurrent_identical_submissions_across_services(monkeypatch):
    s = Setup()
    second = MappingService(repository=s.env.repo, authority=s.env.auth, source_readers=s.env.readers)
    cmd = SubmitMappingCommand(dataset=s.identity, mapping=mapping(s.profile))
    original = s.env.repo.save_mapping
    barrier = Barrier(2, timeout=5)
    def race(record):
        barrier.wait()
        return original(record)
    monkeypatch.setattr(s.env.repo, "save_mapping", race)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = [f.result(timeout=10) for f in [
            pool.submit(s.svc.submit_mapping, cmd, context=s.ctx),
            pool.submit(second.submit_mapping, cmd, context=s.ctx)]]
    assert a == b
    assert second.get_mapping_document(s.identity.dataset_id, a.mapping_document_ref,
                                      context=s.ctx).draft == a


def test_corrupt_full_result_not_accessed_by_unauthorized_caller():
    s, _, _, r, ref, q = setup()
    snapshot = s.env.repo.get_analysis(ref)
    blob = snapshot.artifacts[0]
    s.env.repo._analyses[ref.analysis_id] = replace(snapshot,
        artifacts=(replace(blob, content=b"corruption"), *snapshot.artifacts[1:]))
    fail(Code.ANALYSIS_NOT_FOUND, q.get_analysis, ref, context=s.env.other)
    fail(Code.ARTIFACT_INTEGRITY_ERROR, q.get_analysis, ref, context=s.ctx)
