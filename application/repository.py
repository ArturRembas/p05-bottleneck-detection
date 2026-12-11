"""WP-M2-07.2 candidate internal repository, not a public access boundary.

All records are immutable value objects. The caller must be trusted and enforce
identity, authorization and semantic validation before calling this port.
In-memory storage is process-local and volatile; no production persistence.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from threading import RLock
from typing import Protocol

from application.application_service_protocol import (
    AnalysisRef, ApplicationError, ApplicationErrorCode as Code,
    CommittedAnalysisRef, CreateAnalysisCommand, DatasetIdentity, DatasetProfileView,
    ErrorDetail, MappingRevisionIdentity, ProfileAttribute, RegisterDatasetCommand,
    SubmitMappingCommand,
)
from application.domain_validation import (
    ProposedMappingSnapshot, prepare_mapping_snapshot, profile_config_snapshot,
    require_same_dataset, require_same_revision, validate_analysis_command,
    validate_analysis_ref, validate_dataset_identity, validate_mapping_revision,
    validate_registration, verify_stored_source,
)
from application.resource_limits import RetentionLimits, require_capacity
from core.models.common import SourceFormat
from core.models.mapping import CsvParsingSettings, EventLogMapping


def _fail(code: Code, field: str, message: str) -> None:
    raise ApplicationError(code, message, details=(ErrorDetail(field=field, issue=message),)) from None


def _integrity(field: str) -> None:
    _fail(Code.ARTIFACT_INTEGRITY_ERROR, field, "Invalid or conflicting stored artifact.")


def _ref(value: object, field: str) -> None:
    if type(value) is not str or not value.strip():
        _integrity(field)


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@dataclass(frozen=True, slots=True, kw_only=True)
class DatasetRecord:
    profile: DatasetProfileView
    source_bytes: bytes
    profiling_config: bytes
    profiling_config_sha256: str


@dataclass(frozen=True, slots=True, kw_only=True)
class MappingRecord:
    document_ref: str
    snapshot: ProposedMappingSnapshot


@dataclass(frozen=True, slots=True, kw_only=True)
class ArtifactBlob:
    role: str
    artifact_ref: str
    content: bytes
    sha256: str

    @classmethod
    def from_bytes(cls, *, role: str, artifact_ref: str, content: bytes) -> ArtifactBlob:
        _ref(role, "role")
        _ref(artifact_ref, "artifact_ref")
        if type(content) is not bytes or not content:
            _integrity("content")
        return cls(role=role, artifact_ref=artifact_ref, content=content, sha256=_digest(content))


# Internal snapshot inventory, not a public DTO or a semantic result validator.
REQUIRED_ARTIFACT_ROLES = frozenset({
    "canonical_log", "quality_report", "original_capability_report",
    "execution_capability_report", "mining_result", "detection_result",
    "definitions", "report",
})


@dataclass(frozen=True, slots=True, kw_only=True)
class AnalysisSnapshot:
    ref: CommittedAnalysisRef
    command: CreateAnalysisCommand
    mapping_fingerprint: str
    artifacts: tuple[ArtifactBlob, ...]


class ArtifactRepository(Protocol):
    """Internal persistence port; no authenticated client should access it directly."""
    def save_dataset(self, record: DatasetRecord) -> DatasetRecord: ...
    def get_dataset(self, identity: DatasetIdentity) -> DatasetRecord: ...
    def resolve_dataset_identity(self, dataset_id: str) -> DatasetIdentity: ...
    def resolve_analysis_dataset(self, analysis_id: str) -> DatasetIdentity: ...
    def save_mapping(self, record: MappingRecord) -> MappingRecord: ...
    def get_mapping(self, revision: MappingRevisionIdentity) -> MappingRecord: ...
    def get_mapping_document(self, dataset: DatasetIdentity, document_ref: str) -> MappingRecord: ...
    def commit_analysis(self, snapshot: AnalysisSnapshot) -> AnalysisSnapshot: ...
    def get_analysis(self, ref: AnalysisRef) -> AnalysisSnapshot: ...
    def get_artifact(self, ref: AnalysisRef, artifact_ref: str) -> ArtifactBlob: ...


def _check_dataset(record: DatasetRecord) -> None:
    if type(record) is not DatasetRecord or type(record.profile) is not DatasetProfileView:
        _integrity("dataset")
    profile = record.profile
    validate_dataset_identity(profile.identity)
    verify_stored_source(profile.identity, record.source_bytes)
    validate_registration(RegisterDatasetCommand(source_bytes=record.source_bytes,
                                                 source_format=profile.source_format))
    for value, field in ((profile.profile_ref, "profile_ref"),
                         (profile.profiling_config_ref, "profiling_config_ref")):
        _ref(value, field)
    if type(profile.attributes) is not tuple:
        _integrity("attributes")
    allowed = ({"csv_column"} if profile.source_format == SourceFormat.CSV else
               {"xes_trace_attribute", "xes_event_attribute"})
    seen = set()
    for attribute in profile.attributes:
        if type(attribute) is not ProfileAttribute or type(attribute.scope) is not str or attribute.scope not in allowed:
            _integrity("attribute_scope")
        _ref(attribute.name, "attribute_name")
        key = (attribute.scope, attribute.name)
        if key in seen:
            _integrity("duplicate_attribute")
        seen.add(key)
    if (type(record.profiling_config) is not bytes or
            type(record.profiling_config_sha256) is not str or
            _digest(record.profiling_config) != record.profiling_config_sha256):
        _integrity("profiling_config")
    try:
        payload = json.loads(record.profiling_config)
        csv = CsvParsingSettings.model_validate(payload["csv"]) if profile.source_format == SourceFormat.CSV else None
        expected = profile_config_snapshot(profile.source_format, csv)
    except (ValueError, TypeError, KeyError, ApplicationError):
        _integrity("profiling_config")
    if expected != record.profiling_config:
        _integrity("profiling_config")


def _key(revision: MappingRevisionIdentity) -> tuple[str, str, int, str]:
    return (revision.dataset.dataset_id, revision.mapping_id,
            revision.mapping_version, revision.mapping_contract_version)


def _check_mapping(record: MappingRecord, dataset: DatasetRecord) -> None:
    if type(record) is not MappingRecord or type(record.snapshot) is not ProposedMappingSnapshot:
        _integrity("mapping")
    _ref(record.document_ref, "document_ref")
    snap = record.snapshot
    validate_mapping_revision(snap.revision)
    require_same_dataset(snap.revision.dataset, dataset.profile.identity)
    if type(snap.content) is not bytes or type(snap.fingerprint) is not str or type(snap.fingerprint_version) is not str:
        _integrity("mapping_snapshot")
    try:
        mapping = EventLogMapping.model_validate_json(snap.content)
        checked = prepare_mapping_snapshot(SubmitMappingCommand(dataset=snap.revision.dataset, mapping=mapping),
                                           stored_dataset=dataset.profile.identity,
                                           stored_format=dataset.profile.source_format)
        require_same_revision(snap.revision, checked.revision)
    except (ValueError, TypeError, ApplicationError):
        _integrity("mapping_snapshot")
    if (snap.content, snap.fingerprint, snap.fingerprint_version) != (
            checked.content, checked.fingerprint, checked.fingerprint_version):
        _integrity("mapping_snapshot")


def _check_snapshot(snapshot: AnalysisSnapshot) -> None:
    if type(snapshot) is not AnalysisSnapshot or type(snapshot.ref) is not CommittedAnalysisRef:
        _integrity("analysis_snapshot")
    _ref(snapshot.ref.analysis_id, "analysis_id")
    _ref(snapshot.ref.result_revision, "result_revision")
    validate_analysis_command(snapshot.command)
    if type(snapshot.mapping_fingerprint) is not str or type(snapshot.artifacts) is not tuple:
        _integrity("analysis_snapshot")
    roles, refs = set(), set()
    for blob in snapshot.artifacts:
        if type(blob) is not ArtifactBlob:
            _integrity("artifact")
        _ref(blob.role, "role")
        _ref(blob.artifact_ref, "artifact_ref")
        if (type(blob.content) is not bytes or not blob.content or
                type(blob.sha256) is not str or _digest(blob.content) != blob.sha256):
            _integrity("artifact_content")
        if blob.role in roles or blob.artifact_ref in refs:
            _integrity("artifact_inventory")
        roles.add(blob.role)
        refs.add(blob.artifact_ref)
    if not REQUIRED_ARTIFACT_ROLES.issubset(roles):
        _integrity("artifact_inventory")


class InMemoryArtifactRepository:
    """Single-process candidate store. Atomic writes under one reentrant lock.

    IDs are opaque and supplied by trusted server code; no path resolution.
    Save operations do not prove semantic profiling, trusted approval or valid
    analytical output. Those checks belong to the service before publication.
    """
    def __init__(self, *, retention_limits: RetentionLimits = RetentionLimits()) -> None:
        self._lock = RLock()
        self._limits = retention_limits
        self._payload_bytes = 0
        self._datasets: dict[str, DatasetRecord] = {}
        self._mappings: dict[tuple[str, str, int, str], MappingRecord] = {}
        self._analyses: dict[str, AnalysisSnapshot] = {}

    def save_dataset(self, record: DatasetRecord) -> DatasetRecord:
        with self._lock:
            _check_dataset(record)
            identity = record.profile.identity
            if identity.dataset_id in self._datasets or any(
                old.profile.profile_ref == record.profile.profile_ref for old in self._datasets.values()
            ):
                _integrity("dataset_identity")
            size = len(record.source_bytes) + len(record.profiling_config)
            require_capacity(len(self._datasets), 1, self._limits.max_datasets)
            require_capacity(self._payload_bytes, size, self._limits.max_artifact_bytes)
            self._datasets[identity.dataset_id] = record
            self._payload_bytes += size
            return record

    def get_dataset(self, identity: DatasetIdentity) -> DatasetRecord:
        validate_dataset_identity(identity)
        with self._lock:
            record = self._datasets.get(identity.dataset_id)
            if record is None:
                _fail(Code.DATASET_NOT_FOUND, "dataset", "Dataset not found.")
            require_same_dataset(identity, record.profile.identity)
            _check_dataset(record)
            return record

    def resolve_dataset_identity(self, dataset_id: str) -> DatasetIdentity:
        """Trusted scope lookup only; no source or profile checksum scan."""
        _ref(dataset_id, "dataset_id")
        with self._lock:
            record = self._datasets.get(dataset_id)
            if record is None:
                _fail(Code.DATASET_NOT_FOUND, "dataset", "Dataset not found.")
            identity = record.profile.identity
            validate_dataset_identity(identity)
            if identity.dataset_id != dataset_id:
                _integrity("dataset_identity")
            return identity

    def resolve_analysis_dataset(self, analysis_id: str) -> DatasetIdentity:
        """Trusted scope lookup only; no artifact validation or deserialization."""
        _ref(analysis_id, "analysis_id")
        with self._lock:
            snapshot = self._analyses.get(analysis_id)
            if snapshot is None:
                _fail(Code.ANALYSIS_NOT_FOUND, "analysis", "Analysis not found.")
            if snapshot.ref.analysis_id != analysis_id:
                _integrity("analysis_id")
            identity = snapshot.command.revision.dataset
            validate_dataset_identity(identity)
            return identity

    def save_mapping(self, record: MappingRecord) -> MappingRecord:
        with self._lock:
            if type(record) is not MappingRecord or type(record.snapshot) is not ProposedMappingSnapshot:
                _integrity("mapping")
            revision = record.snapshot.revision
            validate_mapping_revision(revision)
            dataset = self.get_dataset(revision.dataset)
            _check_mapping(record, dataset)
            key = _key(revision)
            existing = self._mappings.get(key)
            if existing is not None:
                if existing == record:
                    return self.get_mapping(revision)
                _fail(Code.MAPPING_REVISION_MISMATCH, "revision", "Mapping revision already exists.")
            if any(old.document_ref == record.document_ref for old in self._mappings.values()):
                _integrity("document_ref")
            size = len(record.snapshot.content)
            require_capacity(len(self._mappings), 1, self._limits.max_mappings)
            require_capacity(self._payload_bytes, size, self._limits.max_artifact_bytes)
            self._mappings[key] = record
            self._payload_bytes += size
            return record

    def get_mapping(self, revision: MappingRevisionIdentity) -> MappingRecord:
        validate_mapping_revision(revision)
        with self._lock:
            dataset = self.get_dataset(revision.dataset)
            key = _key(revision)
            record = self._mappings.get(key)
            if record is None:
                _fail(Code.MAPPING_REVISION_NOT_FOUND, "revision", "Mapping revision not found.")
            require_same_revision(revision, record.snapshot.revision)
            _check_mapping(record, dataset)
            return record

    def get_mapping_document(self, dataset: DatasetIdentity, document_ref: str) -> MappingRecord:
        with self._lock:
            self.get_dataset(dataset)
            _ref(document_ref, "document_ref")
            matches = [(key, record) for key, record in self._mappings.items()
                       if key[0] == dataset.dataset_id and record.document_ref == document_ref]
            if not matches:
                _fail(Code.MAPPING_DOCUMENT_NOT_FOUND, "document_ref", "Mapping document not found.")
            if len(matches) != 1:
                _integrity("document_ref")
            key, record = matches[0]
            validate_mapping_revision(record.snapshot.revision)
            if _key(record.snapshot.revision) != key:
                _integrity("revision")
            return self.get_mapping(record.snapshot.revision)

    def commit_analysis(self, snapshot: AnalysisSnapshot) -> AnalysisSnapshot:
        with self._lock:
            _check_snapshot(snapshot)
            mapping = self.get_mapping(snapshot.command.revision)
            if snapshot.mapping_fingerprint != mapping.snapshot.fingerprint:
                _integrity("mapping_fingerprint")
            if snapshot.ref.analysis_id in self._analyses:
                _fail(Code.RESULT_REVISION_MISMATCH, "analysis_id", "Analysis identity already committed.")
            # Publication is one assignment after ALL checks; no staged reads.
            size = sum(len(blob.content) for blob in snapshot.artifacts)
            require_capacity(len(self._analyses), 1, self._limits.max_analyses)
            require_capacity(self._payload_bytes, size, self._limits.max_artifact_bytes)
            self._analyses[snapshot.ref.analysis_id] = snapshot
            self._payload_bytes += size
            return snapshot

    def get_analysis(self, ref: AnalysisRef) -> AnalysisSnapshot:
        validate_analysis_ref(ref)
        with self._lock:
            snapshot = self._analyses.get(ref.analysis_id)
            if snapshot is None:
                _fail(Code.ANALYSIS_NOT_FOUND, "analysis", "Analysis not found.")
            if snapshot.ref.analysis_id != ref.analysis_id:
                _integrity("analysis_id")
            if ref.result_revision is not None and snapshot.ref.result_revision != ref.result_revision:
                _fail(Code.RESULT_REVISION_MISMATCH, "result_revision", "Result revision does not match.")
            _check_snapshot(snapshot)
            mapping = self.get_mapping(snapshot.command.revision)
            if snapshot.mapping_fingerprint != mapping.snapshot.fingerprint:
                _integrity("mapping_fingerprint")
            return snapshot

    def get_artifact(self, ref: AnalysisRef, artifact_ref: str) -> ArtifactBlob:
        with self._lock:
            snapshot = self.get_analysis(ref)
            _ref(artifact_ref, "artifact_ref")
            for blob in snapshot.artifacts:
                if blob.artifact_ref == artifact_ref:
                    return blob
            _fail(Code.EVIDENCE_NOT_FOUND, "artifact_ref", "Artifact not found in result revision.")
