"""WP-M2-07.11b: exact projections of real committed mining inventories.
The acceptance runner uses the original locked PM4Py environment.
"""
from dataclasses import fields, replace
from inspect import signature
from pathlib import Path
import runpy

import pytest
from application import analysis_service, result_query_service as queries
from application.application_service import ApplicationService
from application.application_service_protocol import (
    AnalysisRef, AnalysisService, ApplicationErrorCode as Code,
    AuthorizeIngestionCommand, CreateAnalysisCommand, SubmitMappingCommand,
)
from application.authorization import Action
from application.dashboard_query_protocol import DashboardAnalysisService
from core.models.capabilities import Capability, EvidenceStatus
from core.models.common import SourceFormat
from core.models.mapping import EventLogMapping
from core.models.mining_outcomes import AnalysisExecutionStatus
from core.models.mining_result import MiningResult
from core.mining.pm4py_adapter import MiningExecutionError
from core.services import mining_service
from test_application_dataset import fail
from test_application_facade import runtime, register

ROOT = Path(__file__).resolve().parents[2]
GEN = runpy.run_path(str(ROOT / 'tools/benchmark_quality_capabilities.py'))
HELPERS = runpy.run_path(str(ROOT / 'tests/integration/test_ingestion_acceptance.py'))
METRICS = (Capability.PROCESSING_DURATION, Capability.QUEUE_WAITING_TIME)


def committed(profile='P2', fmt='csv', alter=None):
    rows = GEN['generate_rows'](profile, 60 if profile == 'P3' else 20)
    if alter:
        alter(rows)
    source = GEN['encode_' + fmt](rows)
    env, svc = runtime()
    p = register(env, svc, source, SourceFormat(fmt))
    m = GEN['build_mapping'](HELPERS, source, tuple(rows[0]), profile, fmt)
    payload = m.to_contract_dict()
    payload['approval'] = {'status': 'proposed'}
    d = svc.submit_mapping(SubmitMappingCommand(dataset=p.identity,
        mapping=EventLogMapping.model_validate(payload)), context=env.ctx)
    assert svc.propose_mapping(p.identity.dataset_id, d.mapping_document_ref,
        context=env.ctx).diagnostics.is_valid
    a = svc.confirm_mapping(d.revision, context=env.ctx)
    g = svc.request_ingestion_authorization(AuthorizeIngestionCommand(
        revision=d.revision, approval_ref=a.approval_ref), context=env.ctx)
    r = svc.create_analysis(CreateAnalysisCommand(revision=d.revision,
        approval_ref=a.approval_ref, ingestion_authorization_ref=g.ingestion_authorization_ref), context=env.ctx)
    ref = AnalysisRef(analysis_id=r.metadata.ref.analysis_id, result_revision=r.metadata.ref.result_revision)
    snap = env.repo.get_analysis(ref)
    mining = MiningResult.model_validate_json(next(b.content for b in snap.artifacts if b.role == 'mining_result'))
    return env, svc, p, r, ref, snap, mining


def assert_parity(view, report, mining):
    meta = report.metadata
    assert view.scope.result == meta.ref
    assert view.scope.case_notion == meta.source.case_notion
    for name in ('canonical_event_view_ref', 'resolved_occurrence_view_ref', 'observation_window_ref'):
        assert getattr(view.scope, name) == getattr(meta.definitions, name)
    eid = next(e.evidence_id for e in report.evidence if e.artifact_ref == meta.artifacts.mining_artifact_ref)
    for metric, series in zip(METRICS, (view.processing, view.waiting), strict=True):
        expected = mining.outcome_for(metric)
        assert series.metric == metric
        assert series.outcome.assessment == expected.assessment
        assert series.outcome.execution_status == expected.status
        assert series.outcome.failure_code == (expected.failure_code.value if expected.failure_code else None)
        assert series.outcome.mining_evidence_id == eid
        if expected.result is None:
            assert (series.provenance, series.support, series.activities) == (None, None, ())
        else:
            assert series.provenance == expected.result.provenance
            assert series.support == expected.result.support
            original = sorted(expected.result.activities, key=lambda a: a.activity)
            assert len(series.activities) == len(original)
            for row, source in zip(series.activities, original, strict=True):
                assert (row.activity, row.candidate_occurrence_count, row.support, row.statistics) == (
                    source.activity, source.candidate_occurrence_count, source.support, source.statistics)
                assert {f.name for f in fields(row)} == {'activity', 'candidate_occurrence_count', 'support', 'statistics'}


@pytest.mark.parametrize('profile', ['P1', 'P2', 'P3'])
@pytest.mark.parametrize('fmt', ['csv', 'xes'])
def test_exact_inventory_parity(profile, fmt):
    env, svc, _, r, ref, _, mining = committed(profile, fmt)
    view = svc.get_activity_performance(ref, context=env.ctx)
    assert_parity(view, r, mining)
    for series, seconds in ((view.processing, 600), (view.waiting, 300)):
        assert len(series.activities) == 5
        assert series.outcome.execution_status == AnalysisExecutionStatus.COMPLETED
        for row in series.activities:
            if profile == 'P1':
                assert row.statistics is None and row.support.evidence_status == EvidenceStatus.UNAVAILABLE
            else:
                assert row.statistics.mean_seconds == seconds
                assert row.statistics.count == 4


@pytest.mark.parametrize('fmt', ['csv', 'xes'])
def test_partial_and_zero_wait(fmt):
    def alter(rows):
        rows[0]['queue_entry'] = rows[0]['start_timestamp']
        # Same activity, one unavailable queue endpoint and three eligible intervals.
        rows[5]['queue_entry'] = ''
    env, svc, _, r, ref, _, mining = committed(fmt=fmt, alter=alter)
    view = svc.get_activity_performance(ref, context=env.ctx)
    assert_parity(view, r, mining)
    w = next(a for a in view.waiting.activities if a.activity == 'Cutting')
    p = next(a for a in view.processing.activities if a.activity == 'Cutting')
    assert w.statistics.count == 3 and w.statistics.zero_count == 1
    assert w.statistics.min_seconds == 0
    assert w.support.evidence_status == EvidenceStatus.PARTIAL
    assert p.statistics.count == 4


@pytest.mark.parametrize('metric', METRICS)
def test_independent_failed_metric(metric, monkeypatch):
    def broken(*a, **k):
        raise MiningExecutionError('SECRET')
    monkeypatch.setattr(mining_service, 'OCCURRENCE_ALGORITHMS', {
        **mining_service.OCCURRENCE_ALGORITHMS, metric: broken})
    env, svc, _, r, ref, _, mining = committed()
    view = svc.get_activity_performance(ref, context=env.ctx)
    assert_parity(view, r, mining)
    failed = view.processing if metric == METRICS[0] else view.waiting
    good = view.waiting if metric == METRICS[0] else view.processing
    assert failed.outcome.failure_code == 'execution_error'
    assert failed.activities == () and failed.support is None
    assert good.activities and good.outcome.execution_status == AnalysisExecutionStatus.COMPLETED
    assert 'SECRET' not in repr(view)


def test_one_restore_no_reexecution_or_mutation(monkeypatch):
    env, svc, p, r, ref, snap, mining = committed()
    def forbidden(*a, **k):
        pytest.fail('A query reexecuted an analytical or write operation')
    for obj, name in ((analysis_service, 'run_mining'), (analysis_service, 'run_detection'),
                      (analysis_service.IngestionService, 'ingest'), (env.readers, 'read'),
                      (env.repo, 'commit_analysis')):
        monkeypatch.setattr(obj, name, forbidden)
    calls = []
    orig = queries._restore
    def restore(s):
        calls.append(s.ref)
        return orig(s)
    monkeypatch.setattr(queries, '_restore', restore)
    env.policy.deny(env.ctx.actor_ref, env.ctx.actor_kind, Action.READ_EVIDENCE, p.identity)
    assert_parity(svc.get_activity_performance(ref, context=env.ctx), r, mining)
    assert calls == [snap.ref]
    assert env.repo.get_analysis(ref) == snap
    assert svc.get_analysis_report(ref, context=env.ctx) == r


@pytest.mark.parametrize('mode,code', [('denied',Code.ANALYSIS_NOT_FOUND),
    ('cross-principal',Code.ANALYSIS_NOT_FOUND), ('missing',Code.ANALYSIS_NOT_FOUND),
    ('revoked',Code.AUTHENTICATION_REQUIRED), ('revision',Code.RESULT_REVISION_MISMATCH)])
def test_authorization_and_revision(mode, code, monkeypatch):
    env, svc, p, _, ref, _, _ = committed()
    ctx = env.ctx
    if mode == 'denied':
        env.policy.deny(ctx.actor_ref, ctx.actor_kind, Action.READ_ANALYSIS, p.identity)
    elif mode == 'cross-principal':
        ctx = env.other
    elif mode == 'missing':
        ref = AnalysisRef(analysis_id='unknown')
    elif mode == 'revoked':
        env.ids.revoke(ctx.authentication_ref)
    else:
        ref = replace(ref, result_revision='wrong')
    def forbidden(*a, **k):
        pytest.fail('Forbidden snapshot reconstruction')
    monkeypatch.setattr(queries, '_restore', forbidden)
    fail(code, svc.get_activity_performance, ref, context=ctx)


def test_revocation_after_projection(monkeypatch):
    env, svc, p, _, ref, _, _ = committed()
    orig = queries._activity_performance
    def project(*a):
        view = orig(*a)
        env.policy.deny(env.ctx.actor_ref, env.ctx.actor_kind, Action.READ_ANALYSIS, p.identity)
        return view
    monkeypatch.setattr(queries, '_activity_performance', project)
    fail(Code.ANALYSIS_NOT_FOUND, svc.get_activity_performance, ref, context=env.ctx)


def test_corruption_rejected():
    env, svc, _, _, ref, snap, _ = committed()
    env.repo._analyses[snap.ref.analysis_id] = replace(snap, artifacts=tuple(
        replace(b, content=b'corrupt') if b.role == 'mining_result' else b for b in snap.artifacts))
    fail(Code.ARTIFACT_INTEGRITY_ERROR, svc.get_activity_performance, ref, context=env.ctx)


def test_revision_omission_and_read_isolation():
    env, svc, _, r, ref, snap, _ = committed()
    v = svc.get_activity_performance(AnalysisRef(analysis_id=ref.analysis_id), context=env.ctx)
    assert v == svc.get_activity_performance(ref, context=env.ctx)
    object.__setattr__(v.processing.activities[0].statistics, 'mean_seconds', 12345)
    assert svc.get_activity_performance(ref, context=env.ctx).processing.activities[0].statistics.mean_seconds == 600
    assert env.repo.get_analysis(ref) == snap


def test_additive_signature():
    assert len([n for n, f in vars(AnalysisService).items() if not n.startswith('_') and callable(f)]) == 14
    assert {n for n,f in vars(DashboardAnalysisService).items() if not n.startswith('_') and callable(f)} == {
        'get_activity_performance','list_cases','get_case_detail'}
    assert signature(ApplicationService.get_activity_performance, eval_str=True) == signature(DashboardAnalysisService.get_activity_performance)
