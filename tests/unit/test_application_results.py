"""Query tests against actual committed snapshots, with fault injection."""
from dataclasses import replace
import json

import pytest

from application import analysis_service
from application import result_query_service as module
from application.application_service_protocol import AnalysisRef, ApplicationErrorCode as Code
from application.authorization import Action
from application.repository import ArtifactBlob
from application.result_query_service import ResultQueryService
from core.models.common import SourceFormat
from core.models.capabilities import Capability
from core.models.mining_outcomes import AnalysisExecutionStatus
from core.mining.pm4py_adapter import MiningExecutionError
from core.mining.registry import EVENT_ALGORITHMS
from test_application_analysis import prepared, execute, snapshot, blobs
from test_application_mapping import SOURCE, XES
from test_application_dataset import fail


METHODS = ("get_analysis", "get_analysis_report", "get_bottlenecks", "get_kpis", "get_frequency_dfg", "get_evidence")


def setup(source=SOURCE, fmt=SourceFormat.CSV):
    s, cmd, svc = prepared(source, fmt)
    s.allow(Action.READ_EVIDENCE)
    r = execute(s, cmd, svc)
    ref = AnalysisRef(analysis_id=r.metadata.ref.analysis_id, result_revision=r.metadata.ref.result_revision)
    q = ResultQueryService(repository=s.env.repo, authority=s.env.auth)
    return s, cmd, svc, r, ref, q


def call(q, method, ref, r, ctx):
    args = (ref, r.evidence[0].evidence_id) if method == "get_evidence" else (ref,)
    return getattr(q, method)(*args, context=ctx)


@pytest.mark.parametrize("source,fmt", [(SOURCE, SourceFormat.CSV), (XES, SourceFormat.XES)])
def test_round_trip_all_operations(source, fmt, monkeypatch):
    s, _, _, r, ref, q = setup(source, fmt)
    def forbidden(*a, **k):
        pytest.fail("Query reexecuted an analytical service")
    monkeypatch.setattr(analysis_service, "run_mining", forbidden)
    monkeypatch.setattr(analysis_service, "run_detection", forbidden)
    monkeypatch.setattr(analysis_service.IngestionService, "ingest", forbidden)
    monkeypatch.setattr(s.env.readers, "read", forbidden)
    assert q.get_analysis(ref, context=s.ctx) == r.metadata
    assert q.get_analysis_report(ref, context=s.ctx) == r
    b = q.get_bottlenecks(ref, context=s.ctx)
    assert (b.metadata, b.detection, b.bindings, b.evidence) == (r.metadata, r.detection, r.candidate_bindings, r.evidence)
    k = q.get_kpis(ref, context=s.ctx)
    assert (k.metadata, k.metrics, k.evidence) == (r.metadata, r.metrics, r.evidence)
    d = q.get_frequency_dfg(ref, context=s.ctx)
    assert d.metadata == r.metadata
    assert d.execution_status == AnalysisExecutionStatus.COMPLETED
    assert d.dfg is not None
    assert len(d.dfg.transitions) == (1 if fmt == SourceFormat.CSV else 0)
    assert d.failure_code is None and d.unavailable_reason is None
    for e in r.evidence:
        assert q.get_evidence(ref, e.evidence_id, context=s.ctx) == e


@pytest.mark.parametrize("method", METHODS)
def test_missing_read_permission(method):
    s, _, _, r, ref, q = setup()
    s.deny(Action.READ_ANALYSIS)
    fail(Code.ANALYSIS_NOT_FOUND, call, q, method, ref, r, s.ctx)


@pytest.mark.parametrize("method", METHODS)
def test_revoked_session(method):
    s, _, _, r, ref, q = setup()
    s.env.ids.revoke(s.ctx.authentication_ref)
    fail(Code.AUTHENTICATION_REQUIRED, call, q, method, ref, r, s.ctx)


@pytest.mark.parametrize("method", METHODS)
def test_cross_principal(method):
    s, _, _, r, ref, q = setup()
    fail(Code.ANALYSIS_NOT_FOUND, call, q, method, ref, r, s.env.other)


@pytest.mark.parametrize("method", METHODS)
def test_wrong_revision(method):
    s, _, _, r, ref, q = setup()
    fail(Code.RESULT_REVISION_MISMATCH, call, q, method, replace(ref, result_revision="wrong"), r, s.ctx)


def test_wrong_revision_hidden_from_unauthorized():
    s, _, _, r, ref, q = setup()
    fail(Code.ANALYSIS_NOT_FOUND, q.get_analysis, replace(ref, result_revision="wrong"), context=s.env.other)


def test_revision_omission_resolves_exact_commit():
    s, _, _, r, ref, q = setup()
    assert q.get_analysis_report(AnalysisRef(analysis_id=ref.analysis_id), context=s.ctx) == r


def test_unknown_analysis():
    s, _, _, r, ref, q = setup()
    fail(Code.ANALYSIS_NOT_FOUND, q.get_analysis, AnalysisRef(analysis_id="unknown"), context=s.ctx)


def test_evidence_permission_separate():
    s, _, _, r, ref, q = setup()
    s.deny(Action.READ_EVIDENCE)
    assert q.get_analysis_report(ref, context=s.ctx) == r
    fail(Code.AUTHORIZATION_DENIED, q.get_evidence, ref, r.evidence[0].evidence_id, context=s.ctx)


@pytest.mark.parametrize("eid", ["unknown", "", None, 42])
def test_bad_evidence_id(eid):
    s, _, _, r, ref, q = setup()
    fail(Code.EVIDENCE_NOT_FOUND, q.get_evidence, ref, eid, context=s.ctx)


def test_cross_result_evidence():
    s, cmd, svc, r, ref, q = setup()
    another = execute(s, cmd, svc)
    fail(Code.EVIDENCE_NOT_FOUND, q.get_evidence, ref, another.evidence[0].evidence_id, context=s.ctx)


def test_return_values_do_not_alias():
    s, _, _, r, ref, q = setup()
    read = q.get_analysis_report(ref, context=s.ctx)
    object.__setattr__(read.detection.provenance, "event_count", 777)
    assert q.get_analysis_report(ref, context=s.ctx) == r


def test_historical_read_after_grant_revocation():
    s, cmd, _, r, ref, q = setup()
    s.env.auth.revoke_grant(cmd.ingestion_authorization_ref)
    assert q.get_analysis_report(ref, context=s.ctx) == r


def test_recheck_after_restore(monkeypatch):
    s, _, _, r, ref, q = setup()
    restore = module._restore
    def changed(*a):
        result = restore(*a)
        s.deny(Action.READ_ANALYSIS)
        return result
    monkeypatch.setattr(module, "_restore", changed)
    fail(Code.ANALYSIS_NOT_FOUND, q.get_analysis_report, ref, context=s.ctx)


def test_dfg_failed_outcome(monkeypatch):
    from core.services import mining_service
    def broken(*a, **k):
        raise MiningExecutionError("SECRET synthetic fault")
    monkeypatch.setattr(mining_service, "EVENT_ALGORITHMS",
                        {**EVENT_ALGORITHMS, Capability.FREQUENCY_DFG: broken})
    s, _, _, r, ref, q = setup()
    d = q.get_frequency_dfg(ref, context=s.ctx)
    assert r.metadata.execution_status == "completed_with_failures"
    assert d.execution_status == AnalysisExecutionStatus.FAILED
    assert d.dfg is None and d.failure_code == "execution_error"
    assert d.unavailable_reason == "failed"
    assert "SECRET" not in repr(d)


def corrupt(s, r, role, transform):
    # Simulate trusted-storage corruption with an updated checksum; not a
    # supported write operation. The original snapshot is immutable via ports.
    original = snapshot(s, r)
    target = next(b for b in original.artifacts if b.role == role)
    content = transform(json.loads(target.content))
    changed = ArtifactBlob.from_bytes(role=role, artifact_ref=target.artifact_ref,
                                      content=analysis_service.json_bytes(content))
    s.env.repo._analyses[original.ref.analysis_id] = replace(original,
        artifacts=tuple(changed if b.role == role else b for b in original.artifacts))


@pytest.mark.parametrize("mutation", ["ref", "count", "approval", "extra", "metric", "evidence", "binding", "group", "limitations", "source"])
def test_corrupt_envelope(mutation):
    s, _, _, r, ref, q = setup()
    def change(d):
        if mutation == "ref": d["metadata"]["ref"]["analysis_id"] = "alien"
        elif mutation == "count": d["metadata"]["event_count"] = 900
        elif mutation == "approval": d["metadata"]["source"]["confirmed_mapping"]["approval_ref"] = "alien"
        elif mutation == "extra": d["unexpected"] = "SECRET"
        elif mutation == "metric": d["metrics"][0]["value"] = 900
        elif mutation == "evidence": d["evidence"][0]["result"]["result_revision"] = "alien"
        elif mutation == "binding": d["candidate_bindings"][0]["ranking_group_id"] = "invented"
        elif mutation == "group": d["ranking_groups"]["invented"] = {}
        elif mutation == "limitations": d["metadata"]["limitations"] = []
        elif mutation == "source": d["metadata"]["source"]["case_notion"] = "alien"
        return d
    corrupt(s, r, "report", change)
    err = fail(Code.ARTIFACT_INTEGRITY_ERROR, q.get_analysis_report, ref, context=s.ctx)
    assert "SECRET" not in str(err)


def test_corrupt_definition():
    s, _, _, r, ref, q = setup()
    def change(d):
        d["items"][r.metadata.definitions.detector_rule_ref]["rule_id"] = "other"
        return d
    corrupt(s, r, "definitions", change)
    fail(Code.ARTIFACT_INTEGRITY_ERROR, q.get_analysis, ref, context=s.ctx)


def test_checksum_corruption():
    s, _, _, r, ref, q = setup()
    orig = snapshot(s, r)
    b = orig.artifacts[0]
    s.env.repo._analyses[orig.ref.analysis_id] = replace(orig, artifacts=(replace(b, content=b"bad"), *orig.artifacts[1:]))
    fail(Code.ARTIFACT_INTEGRITY_ERROR, q.get_analysis, ref, context=s.ctx)


def test_ranked_group_ids_unchanged():
    source = b"case,activity,timestamp\n" + b"".join(
        f"{i},A,2026-01-01T10:00:00Z\n{i},B,2026-01-01T10:05:00Z\n{i},C,2026-01-01T10:06:00Z\n".encode()
        for i in range(3))
    s, _, _, r, ref, q = setup(source)
    b = q.get_bottlenecks(ref, context=s.ctx)
    assert b.bindings == r.candidate_bindings
    assert b.detection.ranking_groups == r.detection.ranking_groups
    assert b.detection.ranking_groups[0].entries[0].rank == 1


@pytest.mark.parametrize("role", ["canonical_log", "quality_report", "detection_result", "original_capability_report"])
def test_cross_artifact_corruption(role):
    s, _, _, r, ref, q = setup()
    def change(d):
        if role == "canonical_log": d["events"][0]["activity"] = "alien"
        elif role == "quality_report": d["provenance"]["case_notion"] = "alien"
        elif role == "detection_result": d["provenance"]["mining_artifact_ref"] = "alien"
        elif role == "original_capability_report": d["capability_report_ref"] = "alien"
        return d
    corrupt(s, r, role, change)
    fail(Code.ARTIFACT_INTEGRITY_ERROR, q.get_analysis_report, ref, context=s.ctx)


def test_l2_positive_and_zero_signals():
    from test_application_mapping import Setup, mapping
    from core.models.mapping import EventLogMapping
    from application.application_service_protocol import CreateAnalysisCommand
    source = b"case,activity,timestamp,start,queue\n" + b"".join(
        f"{i},A,2026-01-01T10:01:00Z,2026-01-01T10:00:00Z,2026-01-01T10:00:00Z\n"
        f"{i},B,2026-01-01T10:05:00Z,2026-01-01T10:03:00Z,2026-01-01T10:01:00Z\n".encode()
        for i in range(3))
    s = Setup(source)
    s.allow(Action.READ_ANALYSIS)
    payload = mapping(s.profile).to_contract_dict()
    payload["field_mapping"].update(start_timestamp={"scope":"csv_column","name":"start"},
                                    queue_entry={"scope":"csv_column","name":"queue"})
    d = s.submit(EventLogMapping.model_validate(payload))
    s.review(d)
    a = s.confirm(d)
    g = s.grant(a)
    cmd = CreateAnalysisCommand(revision=d.revision, approval_ref=a.approval_ref,
                                ingestion_authorization_ref=g.ingestion_authorization_ref)
    svc = analysis_service.DeterministicAnalysisService(repository=s.env.repo, authority=s.env.auth,
                                                        source_readers=s.env.readers)
    r = execute(s,cmd,svc)
    q = ResultQueryService(repository=s.env.repo, authority=s.env.auth)
    ref = AnalysisRef(analysis_id=r.metadata.ref.analysis_id)
    b = q.get_bottlenecks(ref, context=s.ctx)
    assert b.bindings == r.candidate_bindings
    targets = {t.target.identity:t for t in b.detection.l2.targets}
    assert targets[("B",)].rank == 1
    assert targets[("B",)].statistics.mean_seconds == 120
    assert targets[("A",)].ranking_status.value == "no_positive_signal"
