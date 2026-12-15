"""WP-M2-07.7 candidate: revision-bound, authorized result queries.

No analytical execution, raw artifact download, HTTP projection or caching.
The repository is a trusted internal dependency, not an access boundary.
"""
from dataclasses import dataclass
import hashlib
import json
from typing import Callable, Literal, TypeVar

from pydantic import TypeAdapter

from application.analysis_service import json_bytes
from application.application_service_protocol import (
    ActorContext, AnalysisMetadata, AnalysisRef, AnalysisReportView,
    ApplicationError, ApplicationErrorCode as Code, BottleneckView,
    CandidateBinding, CapabilityExecutionView, ErrorDetail, EvidenceDescriptor, Limitation,
    FrequencyDFGView, KPIView, MetricView,
)
from application.authorization import Action, AuthorizationService
from application.dashboard_query_protocol import (
    ActivityPerformanceView, ActivityTimingRow, ActivityTimingSeries,
    OutcomeView, QueryScope, CaseSummary, CaseListView, CaseDetailView,
    PageWindow, PageInfo, MAX_PAGE_LIMIT, EventObservationView, EligibleIntervalView,
)
from application.domain_validation import validate_analysis_ref, require_utc
from application.repository import ArtifactRepository, AnalysisSnapshot, REQUIRED_ARTIFACT_ROLES
from core.capabilities.endpoint_resolution import _primary_role
from core.models.capabilities import Capability, CapabilityReport
from core.models.common import SourceFormat, TimestampSemantics
from core.models.detection_result import DetectionResult
from core.models.detection_ranking import RankingGroupKey
from core.models.mining import FrequencyDFG, OccurrencePerformanceResult, CaseSpanResult
from core.models.event_log import CanonicalEventLog
from core.models.occurrence import EndpointField
from core.models.mining_outcomes import AnalysisExecutionStatus
from core.models.mining_result import MiningResult
from core.models.mapping_context import LOG_FINGERPRINT_VERSION
from core.models.quality import QualityReport


@dataclass(frozen=True, slots=True)
class ReportEnvelope:
    schema_version: Literal["0.1.0"]
    metadata: AnalysisMetadata
    metrics: tuple[MetricView, ...]
    candidate_bindings: tuple[CandidateBinding, ...]
    ranking_groups: dict[str, RankingGroupKey]
    evidence: tuple[EvidenceDescriptor, ...]


# The shared protocol uses TYPE_CHECKING-only core annotations.
_ENVELOPE = TypeAdapter(ReportEnvelope)
_ENVELOPE.rebuild(_types_namespace={
    "SourceFormat": SourceFormat, "TimestampSemantics": TimestampSemantics,
    "AnalysisExecutionStatus": AnalysisExecutionStatus,
})


def _fail(code: Code, message: str) -> None:
    raise ApplicationError(code, message, details=(ErrorDetail(issue=message),)) from None


def _check(condition: bool) -> None:
    if not condition:
        _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Stored result bindings are inconsistent.")


def _unique(values) -> bool:
    values = tuple(values)
    return len(values) == len(set(values))


def _restore(snapshot: AnalysisSnapshot) -> tuple[AnalysisReportView, MiningResult]:
    """Rehydrate and check cross-artifact bindings; never repair or rerank.

    This is consistency validation of trusted stored output, not proof of
    authenticity against an attacker able to replace every stored artifact.
    """
    try:
        blobs = {b.role: b for b in snapshot.artifacts}
        _check(set(blobs) == REQUIRED_ARTIFACT_ROLES)
        refs = {role: b.artifact_ref for role, b in blobs.items()}
        env = _ENVELOPE.validate_json(blobs["report"].content)
        # Exact canonical round trip rejects extra fields and coercions in the
        # internal envelope; its version and serialization are pinned to 07.6.
        _check(json_bytes(env) == blobs["report"].content)
        meta = env.metadata
        confirmation = meta.source.confirmed_mapping
        _check(meta.ref == snapshot.ref and confirmation.draft.revision == snapshot.command.revision
               and confirmation.approval_ref == snapshot.command.approval_ref
               and confirmation.draft.revision_fingerprint == snapshot.mapping_fingerprint
               and meta.artifacts.mapping_revision_fingerprint == snapshot.mapping_fingerprint
               and meta.event_count >= meta.case_count > 0
               and confirmation.status == "confirmed")
        require_utc(meta.timestamp)
        require_utc(confirmation.confirmed_at)
        ar = meta.artifacts
        _check((ar.canonical_log_ref, ar.quality_report_ref, ar.original_capability_report_ref,
                ar.execution_capability_report_ref, ar.mining_artifact_ref, ar.detection_artifact_ref) ==
               tuple(refs[r] for r in ("canonical_log", "quality_report", "original_capability_report",
                                       "execution_capability_report", "mining_result", "detection_result")))
        mining = MiningResult.model_validate_json(blobs["mining_result"].content)
        detection = DetectionResult.model_validate_json(blobs["detection_result"].content)
        original = CapabilityReport.model_validate_json(blobs["original_capability_report"].content)
        execution = CapabilityReport.model_validate_json(blobs["execution_capability_report"].content)
        _check(original == mining.original_capability_report and execution == mining.execution_capability_report
               and original.capability_report_ref == ar.original_capability_report_ref
               and execution.capability_report_ref == ar.execution_capability_report_ref
               and original.provenance.quality_report_ref == ar.quality_report_ref)
        quality = QualityReport.model_validate_json(blobs["quality_report"].content)
        qp = quality.provenance
        revision = snapshot.command.revision
        _check(qp == original.provenance == execution.provenance
               and (quality.counts.normalized_event_count, quality.counts.case_count) ==
               (meta.event_count, meta.case_count)
               and (qp.mapping_id, qp.mapping_version, qp.input_sha256.lower()) ==
               (revision.mapping_id, revision.mapping_version, revision.dataset.input_sha256.lower())
               and (qp.source_format, qp.canonical_schema_version, qp.timestamp_semantics, qp.case_notion) ==
               (meta.source.source_format, meta.source.canonical_schema_version,
                meta.source.source_timestamp_semantics, meta.source.case_notion))
        # 07.6 persists precisely the canonical representation used by the
        # Core fingerprint function. Verify its domain-separated digest.
        _check(hashlib.sha256(LOG_FINGERPRINT_VERSION.encode("ascii") + bytes([0]) +
                              blobs["canonical_log"].content).hexdigest() == ar.canonical_log_sha256)
        expected = (ar.canonical_log_sha256, snapshot.mapping_fingerprint, meta.event_count, meta.case_count)
        p = detection.provenance
        _check((mining.canonical_log_sha256, mining.mapping_revision_fingerprint,
                mining.event_count, mining.case_count) == expected
               and (p.canonical_log_sha256, p.mapping_revision_fingerprint, p.event_count, p.case_count) == expected
               and (p.mining_artifact_ref, p.original_capability_report_ref, p.execution_capability_report_ref) ==
               (ar.mining_artifact_ref, ar.original_capability_report_ref, ar.execution_capability_report_ref))
        for level in (detection.l1, detection.l2, detection.l3):
            outcome = mining.outcome_for(level.source_assessment.capability)
            _check((level.source_assessment, level.execution_status, level.failure_code) ==
                   (outcome.assessment, outcome.status, outcome.failure_code))
        _check(meta.outcomes == tuple(CapabilityExecutionView(
            capability=o.capability.value, execution_status=o.status,
            failure_code=o.failure_code.value if o.failure_code else None) for o in mining.outcomes))
        _check(meta.execution_status == ("completed_with_failures" if mining.has_failures or detection.has_failures else "completed"))
        limits = [Limitation(code="L3_NOT_ASSESSED", description="Capacity hypotheses are not assessed.")]
        for o in mining.outcomes:
            limits.extend(Limitation(code="EVIDENCE_LIMITATION", description=text,
                          affected_capabilities=(o.capability.value,)) for text in o.assessment.limitations)
            if o.status != AnalysisExecutionStatus.COMPLETED:
                limits.append(Limitation(code=o.status.value.upper(), description="Analytical outcome: " + o.status.value,
                                         affected_capabilities=(o.capability.value,)))
        _check(meta.limitations == tuple(limits))
        # Definitions remain revision-local and the rule and policy match the
        # original detector result. No interpretation of arbitrary references.
        defs = json.loads(blobs["definitions"].content)
        names = ("canonical_event_view_ref", "resolved_occurrence_view_ref",
                 "observation_window_ref", "detector_rule_ref", "detector_config_ref")
        definition_refs = tuple(getattr(meta.definitions, name) for name in names)
        _check(definition_refs == tuple(f"{refs['definitions']}:{name}" for name in names)
               and defs["schema_version"] == "0.1.0" and set(defs["items"]) == set(definition_refs))
        _check(defs["items"][meta.definitions.detector_rule_ref] ==
               {"rule_id": p.rule_id, "rule_version": p.rule_version}
               and defs["items"][meta.definitions.detector_config_ref] == detection.policy.model_dump(mode="json")
               and defs["items"][meta.definitions.observation_window_ref] == {"scope": p.scope, "filtering": "none"})
        # The persisted IDs are returned unchanged; validate their bijections.
        evidence = env.evidence
        _check(_unique(e.evidence_id for e in evidence) and _unique(e.artifact_ref for e in evidence)
               and all(e.result == snapshot.ref and e.evidence_id.strip() and e.description.strip() for e in evidence)
               and {e.artifact_ref for e in evidence} == {v for k, v in refs.items() if k != "report"})
        evidence_by_ref = {e.artifact_ref: e.evidence_id for e in evidence}
        metric_evidence = (evidence_by_ref[ar.canonical_log_ref],)
        _check(tuple((m.metric, m.value, m.sample_size) for m in env.metrics) ==
               (("event_count", meta.event_count, meta.event_count), ("case_count", meta.case_count, meta.case_count))
               and all(m.unit == "count" and m.status == "derived" and m.time_semantics == "not_applicable"
                       and m.evidence_ids == metric_evidence and m.unavailable_reason is None for m in env.metrics))
        groups = detection.ranking_groups
        _check(_unique(env.ranking_groups.values()) and all(gid.strip() for gid in env.ranking_groups)
               and set(env.ranking_groups.values()) == {group.key for group in groups})
        group_ids = {key: gid for gid, key in env.ranking_groups.items()}
        ranked = {(t.evidence_category.value, t.target.identity): group_ids[g.key]
                  for g in groups for t in g.entries}
        targets = {(t.evidence_category.value, t.target.identity)
                   for level in (detection.l1, detection.l2) for t in level.targets}
        bindings = env.candidate_bindings
        _check(_unique(b.candidate_id for b in bindings)
               and _unique((b.evidence_category, b.target_identity) for b in bindings)
               and {(b.evidence_category, b.target_identity) for b in bindings} == targets
               and all(b.candidate_id.strip() and b.ranking_group_id == ranked.get((b.evidence_category, b.target_identity))
                       and b.evidence_ids == (evidence_by_ref[ar.detection_artifact_ref], evidence_by_ref[ar.mining_artifact_ref])
                       for b in bindings))
        return AnalysisReportView(metadata=meta, original_capabilities=original,
                                  execution_capabilities=execution, metrics=env.metrics,
                                  detection=detection, candidate_bindings=bindings, evidence=evidence), mining
    except Exception:
        _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Stored result could not be validated.")


_T = TypeVar("_T")


def _activity_performance(report: AnalysisReportView, mining: MiningResult,
                          snapshot: AnalysisSnapshot) -> ActivityPerformanceView:
    """Project validated inventories; never aggregate raw intervals or rank targets."""
    meta = report.metadata
    evidence_id = next(e.evidence_id for e in report.evidence
                       if e.artifact_ref == meta.artifacts.mining_artifact_ref)
    scope = QueryScope(result=meta.ref, case_notion=meta.source.case_notion,
        canonical_event_view_ref=meta.definitions.canonical_event_view_ref,
        resolved_occurrence_view_ref=meta.definitions.resolved_occurrence_view_ref,
        observation_window_ref=meta.definitions.observation_window_ref)

    def series(metric: Literal[Capability.PROCESSING_DURATION, Capability.QUEUE_WAITING_TIME]) -> ActivityTimingSeries:
        outcome = mining.outcome_for(metric)
        state = OutcomeView(assessment=outcome.assessment,
            execution_status=outcome.status,
            failure_code=outcome.failure_code.value if outcome.failure_code else None,
            mining_evidence_id=evidence_id)
        result = outcome.result
        if outcome.status != AnalysisExecutionStatus.COMPLETED:
            _check(result is None)
            return ActivityTimingSeries(metric=metric, outcome=state,
                provenance=None, support=None, activities=())
        _check(type(result) is OccurrencePerformanceResult and result.metric == metric)
        return ActivityTimingSeries(metric=metric, outcome=state,
            provenance=result.provenance, support=result.support,
            activities=tuple(ActivityTimingRow(activity=row.activity,
                candidate_occurrence_count=row.candidate_occurrence_count,
                support=row.support, statistics=row.statistics)
                for row in sorted(result.activities, key=lambda row: row.activity)))

    return ActivityPerformanceView(scope=scope,
        processing=series(Capability.PROCESSING_DURATION),
        waiting=series(Capability.QUEUE_WAITING_TIME))


def _query_error(code: Code, diagnostic: str, message: str) -> None:
    # Transitional mapping: keep the original enum byte-identical until the
    # REST error contract is agreed. Diagnostics are stable and sanitized.
    raise ApplicationError(code, message, details=(ErrorDetail(issue=message,
        diagnostic_code=diagnostic),)) from None


def _page(window: PageWindow, total: int) -> PageInfo:
    if (type(window) is not PageWindow or type(window.offset) is not int
            or type(window.limit) is not int or window.offset < 0
            or not 1 <= window.limit <= MAX_PAGE_LIMIT):
        _query_error(Code.PUBLIC_PROJECTION_UNSUPPORTED, "INVALID_QUERY", "Invalid page window.")
    end = window.offset + window.limit
    return PageInfo(offset=window.offset, limit=window.limit, total=total,
                    next_offset=end if end < total else None)


def _scope(report):
    m = report.metadata
    return QueryScope(result=m.ref, case_notion=m.source.case_notion,
        canonical_event_view_ref=m.definitions.canonical_event_view_ref,
        resolved_occurrence_view_ref=m.definitions.resolved_occurrence_view_ref,
        observation_window_ref=m.definitions.observation_window_ref)


def _eid(report, ref):
    return next(e.evidence_id for e in report.evidence if e.artifact_ref == ref)


def _outcome(report, mining, metric):
    o = mining.outcome_for(metric)
    return OutcomeView(assessment=o.assessment, execution_status=o.status,
        failure_code=o.failure_code.value if o.failure_code else None,
        mining_evidence_id=_eid(report, report.metadata.artifacts.mining_artifact_ref))


def _case_inventory(report, mining, snapshot):
    """Validate the canonical model and completed span inventory of this snapshot."""
    try:
        blob = next(b for b in snapshot.artifacts if b.role == "canonical_log")
        log = CanonicalEventLog.model_validate_json(blob.content)
        _check(json_bytes(log) == blob.content)
        m, l = report.metadata, log.metadata
        rev = snapshot.command.revision
        _check((l.schema_version, l.input_sha256.lower(), l.source_format, l.case_notion,
                l.mapping_id, l.mapping_version, l.timestamp_semantics, l.normalized_timezone,
                l.quality_report_ref) ==
               (m.source.canonical_schema_version, rev.dataset.input_sha256.lower(),
                m.source.source_format, m.source.case_notion, rev.mapping_id, rev.mapping_version,
                m.source.source_timestamp_semantics, m.source.normalized_timezone,
                m.artifacts.quality_report_ref))
        _check(len(log.events) == m.event_count)
        key = lambda e: (e.case_id, e.timestamp, e.source_event_index)
        _check(all(key(a) <= key(b) for a,b in zip(log.events, log.events[1:])))
        grouped = {}
        for e in log.events:
            grouped.setdefault(e.case_id, []).append(e)
        _check(len(grouped) == m.case_count)
        o = mining.outcome_for(Capability.OBSERVED_CASE_SPAN)
        spans = {}
        if o.status == AnalysisExecutionStatus.COMPLETED:
            _check(type(o.result) is CaseSpanResult)
            spans = {s.case_id: s for s in o.result.spans}
            _check(set(spans) == set(grouped))
        else:
            _check(o.result is None)
        summaries = {}
        for case_id, events in grouped.items():
            first, last = events[0], events[-1]
            span = spans.get(case_id)
            if span is not None:
                _check((span.event_count, span.first_event_index, span.last_event_index,
                        span.first_timestamp, span.last_timestamp) ==
                       (len(events), first.source_event_index, last.source_event_index,
                        first.timestamp, last.timestamp))
            summaries[case_id] = CaseSummary(case_id=case_id, event_count=len(events),
                first_timestamp=first.timestamp, last_timestamp=last.timestamp,
                observed_span_seconds=span.duration_seconds if span is not None else None)
        return log, grouped, summaries
    except Exception:
        _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Stored case inventory could not be validated.")


def _case_list(report, mining, snapshot, window):
    _page(window, 0)
    _, _, summaries = _case_inventory(report, mining, snapshot)
    ordered = tuple(summaries[k] for k in sorted(summaries))
    page = _page(window, len(ordered))
    return CaseListView(scope=_scope(report),
        canonical_evidence_id=_eid(report, report.metadata.artifacts.canonical_log_ref),
        span_outcome=_outcome(report, mining, Capability.OBSERVED_CASE_SPAN),
        page=page, cases=ordered[page.offset:page.offset+page.limit])


def _validate_occurrence_references(occ, by_index, semantics):
    """Check stored endpoint roles and member identity, without regrouping.

    Reuse the Core's existing primary timestamp interpretation. This validates
    the evidence of a declared occurrence, not completeness of correlation or
    authenticity of a wholly replaced snapshot.
    """
    expected = {role: set() for role in ("queue_entry", "start", "completion")}
    for index in occ.source_event_indices:
        event = by_index.get(index)
        _check(event is not None and (event.case_id, event.activity, event.activity_instance_id) ==
               (occ.case_id, occ.activity, occ.activity_instance_id))
        if event.queue_entry is not None:
            expected["queue_entry"].add((index, EndpointField.QUEUE_ENTRY))
        if event.start_timestamp is not None:
            expected["start"].add((index, EndpointField.START_TIMESTAMP))
        role = _primary_role(event, semantics)
        _check(role is not None)
        expected[role].add((index, EndpointField.TIMESTAMP))
    for role, refs in expected.items():
        endpoint = getattr(occ, role)
        _check({obs.reference for obs in endpoint.observations} == refs)
        for obs in endpoint.observations:
            _check(getattr(by_index[obs.source_event_index], obs.field.value) == obs.timestamp)


def _case_detail(report, mining, snapshot, case_id, event_window, interval_window):
    _page(event_window, 0)
    _page(interval_window, 0)
    if type(case_id) is not str or not case_id.strip():
        _query_error(Code.PUBLIC_PROJECTION_UNSUPPORTED, "INVALID_QUERY", "Invalid case identifier.")
    log, grouped, summaries = _case_inventory(report, mining, snapshot)
    if case_id not in grouped:
        _query_error(Code.EVIDENCE_NOT_FOUND, "CASE_NOT_FOUND", "Case not found in result revision.")
    events = grouped[case_id]
    by_index = {e.source_event_index: e for e in log.events}
    intervals = []
    try:
        for metric in (Capability.PROCESSING_DURATION, Capability.QUEUE_WAITING_TIME):
            outcome = mining.outcome_for(metric)
            if outcome.status != AnalysisExecutionStatus.COMPLETED:
                _check(outcome.result is None)
                continue
            result = outcome.result
            _check(type(result) is OccurrencePerformanceResult and result.metric == metric)
            # Validate every eligible interval's references, including other cases,
            # before using this inventory. Do not infer new occurrence associations.
            for row in sorted(result.activities, key=lambda a: a.activity):
                for item in sorted(row.evidence, key=lambda e: e.occurrence.source_event_indices):
                    occ = item.occurrence
                    _check(item.metric == metric and occ.activity == row.activity)
                    _validate_occurrence_references(occ, by_index, log.metadata.timestamp_semantics)
                    if occ.case_id != case_id:
                        continue
                    start, end = ((occ.start.instant, occ.completion.instant)
                                  if metric == Capability.PROCESSING_DURATION else
                                  (occ.queue_entry.instant, occ.start.instant))
                    _check(start is not None and end is not None)
                    intervals.append(EligibleIntervalView(metric=metric, activity=occ.activity,
                        source_event_indices=occ.source_event_indices, start=start, end=end,
                        duration_microseconds=item.duration_microseconds,
                        duration_seconds=item.duration_seconds))
    except Exception:
        _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Stored occurrence references could not be validated.")
    ep, ip = _page(event_window, len(events)), _page(interval_window, len(intervals))
    return CaseDetailView(scope=_scope(report),
        canonical_evidence_id=_eid(report, report.metadata.artifacts.canonical_log_ref),
        case=summaries[case_id], span_outcome=_outcome(report, mining, Capability.OBSERVED_CASE_SPAN),
        processing_outcome=_outcome(report, mining, Capability.PROCESSING_DURATION),
        waiting_outcome=_outcome(report, mining, Capability.QUEUE_WAITING_TIME),
        event_page=ep, events=tuple(EventObservationView(source_event_index=e.source_event_index,
            activity=e.activity, timestamp=e.timestamp, lifecycle=e.lifecycle)
            for e in events[ep.offset:ep.offset+ep.limit]),
        interval_page=ip, intervals=tuple(intervals[ip.offset:ip.offset+ip.limit]))


class ResultQueryService:
    """Read one immutable result, using dataset ACLs at every invocation.

    READ_ANALYSIS permits the report and its descriptor inventory.
    Direct descriptor lookup additionally requires READ_EVIDENCE.
    Revoked ingestion grants do not revoke access to historical results.
    """
    def __init__(self, *, repository: ArtifactRepository, authority: AuthorizationService) -> None:
        self._repository, self._authority = repository, authority

    def _load(self, analysis: AnalysisRef, context: ActorContext, *,
              evidence: bool = False) -> tuple[AnalysisReportView, MiningResult]:
        return self._read(analysis, context, lambda report, mining, snapshot: (report, mining),
                          evidence=evidence)

    def _read(self, analysis: AnalysisRef, context: ActorContext,
              project: Callable[[AnalysisReportView, MiningResult, AnalysisSnapshot], _T], *,
              evidence: bool = False, case_access: bool = False) -> _T:
        """Resolve, authorize, restore once, project, then coordinate final read."""
        self._authority.authenticate(context)
        validate_analysis_ref(analysis)
        try:
            # Resolve only the trusted scope before accessing result content.
            try:
                dataset = self._repository.resolve_analysis_dataset(analysis.analysis_id)
                self._authority.require_access(context, Action.READ_ANALYSIS, dataset)
            except ApplicationError as exc:
                if exc.code in (Code.ANALYSIS_NOT_FOUND, Code.AUTHORIZATION_DENIED):
                    _fail(Code.ANALYSIS_NOT_FOUND, "Analysis not found.")
                raise
            if evidence:
                self._authority.require_access(context, Action.READ_EVIDENCE, dataset)
            if case_access and self._authority.authenticate(context).actor_kind not in ("human", "service"):
                _fail(Code.AUTHORIZATION_DENIED, "Case query is not authorized.")
            snapshot = self._repository.get_analysis(analysis)
            _check(snapshot.command.revision.dataset == dataset)
            report, mining = _restore(snapshot)
            # Delay projection errors until the final access decision as well.
            projection_error = None
            try:
                view = project(report, mining, snapshot)
            except ApplicationError as exc:
                projection_error = exc
            # One local authorization decision after reconstruction. Revocation
            # after this point cannot recall a response already authorized.
            with self._authority.coordinated_decision(repository=self._repository):
                try:
                    self._authority.require_access(context, Action.READ_ANALYSIS, dataset)
                except ApplicationError as exc:
                    if exc.code == Code.AUTHORIZATION_DENIED:
                        _fail(Code.ANALYSIS_NOT_FOUND, "Analysis not found.")
                    raise
                if evidence:
                    self._authority.require_access(context, Action.READ_EVIDENCE, dataset)
                if case_access and self._authority.authenticate(context).actor_kind not in ("human", "service"):
                    _fail(Code.AUTHORIZATION_DENIED, "Case query is not authorized.")
            if projection_error is not None:
                raise projection_error
            return view
        except ApplicationError:
            raise
        except Exception:
            _fail(Code.INTERNAL_ERROR, "Result query could not be completed.")

    def get_analysis(self, analysis: AnalysisRef, *, context: ActorContext) -> AnalysisMetadata:
        return self._load(analysis, context)[0].metadata

    def get_analysis_report(self, analysis: AnalysisRef, *, context: ActorContext) -> AnalysisReportView:
        return self._load(analysis, context)[0]

    def get_bottlenecks(self, analysis: AnalysisRef, *, context: ActorContext) -> BottleneckView:
        report, _ = self._load(analysis, context)
        return BottleneckView(metadata=report.metadata, detection=report.detection,
                              bindings=report.candidate_bindings, evidence=report.evidence)

    def get_kpis(self, analysis: AnalysisRef, *, context: ActorContext) -> KPIView:
        report, _ = self._load(analysis, context)
        return KPIView(metadata=report.metadata, metrics=report.metrics, evidence=report.evidence)

    def get_frequency_dfg(self, analysis: AnalysisRef, *, context: ActorContext) -> FrequencyDFGView:
        report, mining = self._load(analysis, context)
        outcome = mining.outcome_for(Capability.FREQUENCY_DFG)
        dfg = outcome.result
        _check(dfg is None or type(dfg) is FrequencyDFG)
        reason = None
        if outcome.status != AnalysisExecutionStatus.COMPLETED:
            reason = outcome.status.value
        return FrequencyDFGView(metadata=report.metadata, execution_status=outcome.status,
            dfg=dfg, evidence=report.evidence,
            failure_code=outcome.failure_code.value if outcome.failure_code else None,
            unavailable_reason=reason)

    def get_evidence(self, analysis: AnalysisRef, evidence_id: str, *, context: ActorContext) -> EvidenceDescriptor:
        report, _ = self._load(analysis, context, evidence=True)
        if type(evidence_id) is str and evidence_id.strip():
            for descriptor in report.evidence:
                if descriptor.evidence_id == evidence_id:
                    return descriptor
        _fail(Code.EVIDENCE_NOT_FOUND, "Evidence not found in result revision.")

    def get_activity_performance(self, analysis: AnalysisRef, *, context: ActorContext) -> ActivityPerformanceView:
        return self._read(analysis, context, _activity_performance)

    def list_cases(self, analysis: AnalysisRef, *, context: ActorContext,
                   page: PageWindow = PageWindow()) -> CaseListView:
        return self._read(analysis, context, lambda r,m,s: _case_list(r,m,s,page),
                          evidence=True, case_access=True)

    def get_case_detail(self, analysis: AnalysisRef, case_id: str, *,
                        context: ActorContext, event_page: PageWindow = PageWindow(),
                        interval_page: PageWindow = PageWindow()) -> CaseDetailView:
        return self._read(analysis, context,
            lambda r,m,s: _case_detail(r,m,s,case_id,event_page,interval_page),
            evidence=True, case_access=True)
