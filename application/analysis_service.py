"""WP-M2-07.6: synchronous, trusted orchestration (candidate, no HTTP).

Only this service constructs committed analysis snapshots. The repository is
internal. The same instance of authority/repository/readers must be wired by
trusted server configuration. No client-supplied policy or mining result.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timezone
from enum import Enum
import json
from threading import RLock
from typing import Callable
from uuid import uuid4

from pydantic import BaseModel

from application.application_service_protocol import (
    ActorContext, AnalysisDefinitions, AnalysisMetadata, AnalysisReportView,
    ApplicationError, ApplicationErrorCode as Code, ArtifactRefs, CandidateBinding,
    CapabilityExecutionView, CommittedAnalysisRef, CreateAnalysisCommand,
    ErrorDetail, EvidenceDescriptor, Limitation, MappingConfirmationView,
    MappingDraftRef, MetricView, SourceView,
)
from application.authorization import Action, AuthorizationService
from application.dataset_service import require_profile_config
from application.domain_validation import require_utc, validate_analysis_command
from application.repository import AnalysisSnapshot, ArtifactBlob, ArtifactRepository
from core.ingestion.source_reader import SourceReaderRegistry
from core.models.detection import DetectionPolicy, RankingStatus
from core.models.mapping_revision import revision_fingerprint
from core.models.mapping_context import canonical_log_sha256
from core.models.mining_outcomes import AnalysisExecutionStatus
from core.services.ingestion_service import IngestionService, IngestionStage
from core.services.mining_service import run_mining
from core.services.detection_service import run_detection


def _fail(code: Code, message: str) -> None:
    raise ApplicationError(code, message, details=(ErrorDetail(issue=message),)) from None


def _require(condition: bool) -> None:
    if not condition:
        _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Analysis artifact binding is inconsistent.")


def _json_value(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", warnings="error")
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return require_utc(value).isoformat()
    if is_dataclass(value):
        return {f.name: _json_value(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {k: _json_value(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(v) for v in value]
    return value


def json_bytes(value) -> bytes:
    """Versioned documents use strict JSON; no nonfinite floats or default=str."""
    return json.dumps(_json_value(value), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("utf-8")


@dataclass(frozen=True, slots=True)
class FailedAttempt:
    analysis_id: str
    stage: str
    error_code: Code


class DeterministicAnalysisService:
    """Create and atomically publish one snapshot per server-generated ID.

    Audit is a bounded, process-local diagnostic record of failed attempts;
    it is not a durable security audit. No source values or raw exceptions.
    Publication coordinates local revocation; no distributed transaction.
    """
    def __init__(self, *, repository: ArtifactRepository, authority: AuthorizationService,
                 source_readers: SourceReaderRegistry,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 policy: DetectionPolicy = DetectionPolicy()) -> None:
        self._repository, self._authority, self._readers = repository, authority, source_readers
        self._clock = clock
        self._policy = DetectionPolicy.model_validate(policy.model_dump(warnings="error"))
        self._audit_lock = RLock()
        self._failed: deque[FailedAttempt] = deque(maxlen=256)

    def failed_attempts(self) -> tuple[FailedAttempt, ...]:
        """Internal diagnostics only; never expose as an HTTP operation."""
        with self._audit_lock:
            return tuple(self._failed)

    def _record_failure(self, analysis_id: str, stage: str, code: Code) -> None:
        with self._audit_lock:
            self._failed.append(FailedAttempt(analysis_id, stage, code))

    def create_analysis(self, command: CreateAnalysisCommand, *, context: ActorContext) -> AnalysisReportView:
        ref = CommittedAnalysisRef(analysis_id=f"analysis-{uuid4().hex}", result_revision=f"result-{uuid4().hex}")
        stage = "admission"
        try:
            validate_analysis_command(command)
            binding = self._authority.prepare_ingestion(command, context=context)
            # Returning the report also discloses analysis/evidence descriptors.
            self._authority.require_access(context, Action.READ_ANALYSIS, command.revision.dataset)
            dataset = self._repository.get_dataset(command.revision.dataset)
            record = self._repository.get_mapping(command.revision)
            mapping = binding.confirmed_mapping()
            require_profile_config(dataset, csv_settings=mapping.transformations.csv)
            fingerprint = record.snapshot.fingerprint
            _require(binding.source_bytes == dataset.source_bytes and
                     revision_fingerprint(binding.confirmed_bytes) == fingerprint and
                     mapping.approval.approval_ref == command.approval_ref)
            roles = ("canonical_log", "quality_report", "original_capability_report",
                     "execution_capability_report", "mining_result", "detection_result",
                     "definitions", "report")
            refs = {role: f"{ref.result_revision}:{role}" for role in roles}
            stage = "ingestion"
            ingestion = IngestionService(approval_reader=binding, authorizer=binding,
                                         source_readers=self._readers).ingest(
                binding.source_bytes, mapping, authorization_ref=command.ingestion_authorization_ref,
                quality_report_ref=refs["quality_report"])
            if not ingestion.is_successful:
                code = {IngestionStage.CONFIRMATION: Code.APPROVAL_INVALID,
                        IngestionStage.AUTHORIZATION: Code.INGESTION_NOT_AUTHORIZED}.get(
                            ingestion.stage, Code.INVALID_SOURCE)
                _fail(code, "Ingestion did not complete successfully.")
            log, verified = ingestion.canonical_log, ingestion.mapping_context
            _require(log is not None and verified is not None)
            verified.assert_matches_log(log)
            digest = canonical_log_sha256(log)
            _require(verified.revision_fingerprint == fingerprint and
                     verified.approval_ref == command.approval_ref and
                     verified.input_sha256.lower() == command.revision.dataset.input_sha256.lower() and
                     log.metadata.quality_report_ref == refs["quality_report"])
            counts = (len(log.events), len({e.case_id for e in log.events}))
            stage = "mining"
            mined = run_mining(ingestion, capability_report_ref=refs["original_capability_report"],
                               execution_capability_report_ref=refs["execution_capability_report"])
            mining = mined.mining_result
            assessment = mined.quality_assessment
            quality = assessment.quality_report
            original, execution = mining.original_capability_report, mining.execution_capability_report
            _require(assessment.mapping_context == verified and assessment.capability_report == original and
                     original.provenance == execution.provenance == quality.provenance and
                     quality.provenance.quality_report_ref == refs["quality_report"] and
                     (quality.counts.normalized_event_count, quality.counts.case_count) == counts and
                     original.capability_report_ref == refs["original_capability_report"] and
                     execution.capability_report_ref == refs["execution_capability_report"] and
                     (mining.canonical_log_sha256, mining.mapping_revision_fingerprint) == (digest, fingerprint) and
                     (mining.event_count, mining.case_count) == counts)
            stage = "detection"
            detection = run_detection(mining, self._policy, mining_artifact_ref=refs["mining_result"])
            p = detection.provenance
            _require((p.mining_artifact_ref, p.original_capability_report_ref,
                      p.execution_capability_report_ref, p.canonical_log_sha256,
                      p.mapping_revision_fingerprint, p.event_count, p.case_count) == (
                      refs["mining_result"], refs["original_capability_report"], refs["execution_capability_report"],
                      digest, fingerprint, *counts) and detection.policy == self._policy and
                     p.scope == "full_observed_log")
            for level in (detection.l1, detection.l2, detection.l3):
                outcome = mining.outcome_for(level.source_assessment.capability)
                _require((level.source_assessment, level.execution_status, level.failure_code) ==
                         (outcome.assessment, outcome.status, outcome.failure_code))
            stage = "assembly"
            defs = AnalysisDefinitions(**{name: f"{refs['definitions']}:{name}" for name in (
                "canonical_event_view_ref", "resolved_occurrence_view_ref", "observation_window_ref",
                "detector_rule_ref", "detector_config_ref")})
            definitions = {"schema_version": "0.1.0", "items": {
                defs.canonical_event_view_ref: {"view": "canonical_event", "ordering": "timestamp_then_source_event_index"},
                defs.resolved_occurrence_view_ref: {"view": "resolved_occurrence", "correlation_rule": verified.correlation_rule,
                    "timestamp_semantics": verified.timestamp_semantics},
                defs.observation_window_ref: {"scope": p.scope, "filtering": "none"},
                defs.detector_rule_ref: {"rule_id": p.rule_id, "rule_version": p.rule_version},
                defs.detector_config_ref: self._policy,
            }}
            artifact_refs = ArtifactRefs(canonical_log_ref=refs["canonical_log"], quality_report_ref=refs["quality_report"],
                original_capability_report_ref=refs["original_capability_report"], execution_capability_report_ref=refs["execution_capability_report"],
                mining_artifact_ref=refs["mining_result"], detection_artifact_ref=refs["detection_result"],
                canonical_log_sha256=digest, mapping_revision_fingerprint=fingerprint)
            confirmation = MappingConfirmationView(draft=MappingDraftRef(revision=record.snapshot.revision,
                mapping_document_ref=record.document_ref, fingerprint_version=record.snapshot.fingerprint_version,
                revision_fingerprint=fingerprint), approval_ref=command.approval_ref,
                actor_ref=mapping.approval.actor_ref, confirmed_at=require_utc(mapping.approval.confirmed_at))
            source = SourceView(confirmed_mapping=confirmation, source_format=log.metadata.source_format,
                canonical_schema_version=log.metadata.schema_version, source_timestamp_semantics=log.metadata.timestamp_semantics,
                case_notion=log.metadata.case_notion, normalized_timezone="UTC")
            outcomes = tuple(CapabilityExecutionView(capability=o.capability.value, execution_status=o.status,
                failure_code=o.failure_code.value if o.failure_code is not None else None) for o in mining.outcomes)
            limitations = [Limitation(code="L3_NOT_ASSESSED", description="Capacity hypotheses are not assessed.")]
            for o in mining.outcomes:
                for text in o.assessment.limitations:
                    limitations.append(Limitation(code="EVIDENCE_LIMITATION", description=text, affected_capabilities=(o.capability.value,)))
                if o.status != AnalysisExecutionStatus.COMPLETED:
                    limitations.append(Limitation(code=o.status.value.upper(), description="Analytical outcome: " + o.status.value,
                                                  affected_capabilities=(o.capability.value,)))
            meta = AnalysisMetadata(ref=ref, timestamp=require_utc(self._clock()),
                execution_status="completed_with_failures" if mining.has_failures or detection.has_failures else "completed",
                source=source, artifacts=artifact_refs, definitions=defs, event_count=counts[0], case_count=counts[1],
                outcomes=outcomes, limitations=tuple(limitations))
            # Descriptors are scoped to this revision. No raw bytes or evidence paths.
            evidence = tuple(EvidenceDescriptor(result=ref, evidence_id=f"{ref.result_revision}:evidence:{role}",
                artifact_ref=refs[role], description=role.replace("_", " ")) for role in roles if role != "report")
            ids = {e.artifact_ref: e.evidence_id for e in evidence}
            metrics = tuple(MetricView(metric=name, value=count, unit="count", status="derived", time_semantics="not_applicable",
                sample_size=count, method=method, evidence_ids=(ids[refs["canonical_log"]],), algorithm_version="0.1.0")
                for name, count, method in (("event_count", counts[0], "Count canonical observations"),
                                            ("case_count", counts[1], "Count distinct canonical case identifiers")))
            # Preserve full group identity. No re-ranking, merging or synthetic targets.
            group_ids = {}
            groups = {}
            for i, group in enumerate(detection.ranking_groups):
                gid = f"{ref.result_revision}:group:{i}"
                groups[gid] = group.key
                for target in group.entries:
                    key = (target.evidence_category, target.target.identity)
                    _require(key not in group_ids)
                    group_ids[key] = gid
            bindings = []
            for level in (detection.l1, detection.l2):
                for target in level.targets:
                    gid = group_ids.get((target.evidence_category, target.target.identity))
                    _require((gid is not None) == (target.ranking_status == RankingStatus.RANKED))
                    bindings.append(CandidateBinding(evidence_category=target.evidence_category.value,
                        target_identity=target.target.identity, candidate_id=f"{ref.result_revision}:candidate:{len(bindings)}",
                        ranking_group_id=gid, evidence_ids=(ids[refs["detection_result"]], ids[refs["mining_result"]])))
            report = AnalysisReportView(metadata=meta, original_capabilities=original, execution_capabilities=execution,
                metrics=metrics, detection=detection, candidate_bindings=tuple(bindings), evidence=evidence)
            # The report envelope is normalized: large artifacts are stored once.
            report_doc = {"schema_version": "0.1.0", "metadata": meta, "metrics": metrics,
                          "candidate_bindings": tuple(bindings), "ranking_groups": groups, "evidence": evidence}
            objects = dict(canonical_log=log, quality_report=quality, original_capability_report=original,
                execution_capability_report=execution, mining_result=mining, detection_result=detection,
                definitions=definitions, report=report_doc)
            blobs = tuple(ArtifactBlob.from_bytes(role=role, artifact_ref=refs[role], content=json_bytes(objects[role])) for role in roles)
            snapshot = AnalysisSnapshot(ref=ref, command=command, mapping_fingerprint=fingerprint, artifacts=blobs)
            stage = "publication"
            self._authority.commit_authorized_analysis(
                snapshot, context=context, repository=self._repository)
            return report
        except ApplicationError as error:
            self._record_failure(ref.analysis_id, stage, error.code)
            raise
        except Exception:
            self._record_failure(ref.analysis_id, stage, Code.INTERNAL_ERROR)
            _fail(Code.INTERNAL_ERROR, "Analysis could not be finalized.")
