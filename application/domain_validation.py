"""WP-M2-07.1 candidate: pure application boundary validations.

This module neither authenticates actors nor resolves trusted artifacts.
No operation here grants permissions, confirms mappings or executes analysis.
"""
from __future__ import annotations

import codecs
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from application.application_service_protocol import (
    ActorContext, AnalysisRef, ApplicationError, ApplicationErrorCode as Code,
    AuthorizeIngestionCommand, CreateAnalysisCommand, DatasetIdentity,
    ErrorDetail, MappingRevisionIdentity, RegisterDatasetCommand,
    SubmitMappingCommand,
)
from core.ingestion.csv_reader import SUPPORTED_ENCODINGS
from core.models.common import ApprovalStatus, SourceFormat
from core.models.mapping import CsvParsingSettings, EventLogMapping
from core.models.mapping_revision import (
    FINGERPRINT_VERSION, revision_fingerprint, snapshot_mapping,
)

MAX_SOURCE_BYTES = 50 * 1024 * 1024
PROFILE_CONFIG_VERSION = "p05:profile-config:v1"


def _reject(code: Code, field: str, message: str) -> None:
    # Only caller-independent, constant strings are used in diagnostics.
    raise ApplicationError(code, message, details=(
        ErrorDetail(field=field, issue=message),
    )) from None


def _instance(value: object, expected: type, code: Code, field: str) -> None:
    if type(value) is not expected:
        _reject(code, field, "Invalid application input type.")


def _ref(value: object, code: Code, field: str) -> None:
    if type(value) is not str or not value.strip():
        _reject(code, field, "A nonblank reference is required.")


def _hash(value: object, code: Code, field: str) -> str:
    if type(value) is not str or re.fullmatch(r"[a-fA-F0-9]{64}", value) is None:
        _reject(code, field, "A SHA-256 hexadecimal digest is required.")
    return value.lower()


def validate_actor_context(context: ActorContext) -> None:
    """Shape only; never treat this check as authentication."""
    code = Code.AUTHENTICATION_REQUIRED
    _instance(context, ActorContext, code, "context")
    for field in ("actor_ref", "authentication_ref", "request_id"):
        _ref(getattr(context, field), code, field)
    if type(context.actor_kind) is not str or context.actor_kind not in (
        "human", "service", "agent"
    ):
        _reject(code, "actor_kind", "Invalid actor kind.")


def require_human_context(context: ActorContext) -> None:
    """Necessary condition for confirmation, not sufficient authorization."""
    validate_actor_context(context)
    if context.actor_kind != "human":
        _reject(Code.AUTHORIZATION_DENIED, "actor_kind",
                "This operation requires a human actor.")


def validate_dataset_identity(identity: DatasetIdentity) -> None:
    code = Code.DATASET_ID_MISMATCH
    _instance(identity, DatasetIdentity, code, "dataset")
    _ref(identity.dataset_id, code, "dataset_id")
    _hash(identity.input_sha256, code, "input_sha256")


def require_same_dataset(requested: DatasetIdentity,
                         stored: DatasetIdentity) -> None:
    """Compare exact logical ID and content hash; stored must be trusted."""
    validate_dataset_identity(requested)
    validate_dataset_identity(stored)
    if (requested.dataset_id != stored.dataset_id or
            requested.input_sha256.lower() != stored.input_sha256.lower()):
        _reject(Code.DATASET_ID_MISMATCH, "dataset",
                "Dataset identity does not match the stored dataset.")


def validate_registration(command: RegisterDatasetCommand, *,
                          max_source_bytes: int = MAX_SOURCE_BYTES) -> str:
    """Validate immutable source bytes, return digest of actual bytes."""
    if type(max_source_bytes) is not int or max_source_bytes <= 0:
        raise ValueError("Invalid server source size configuration.")
    _instance(command, RegisterDatasetCommand, Code.INVALID_SOURCE, "command")
    if type(command.source_format) is not SourceFormat:
        _reject(Code.UNSUPPORTED_LOG_FORMAT, "source_format",
                "An explicit supported source format is required.")
    if type(command.source_bytes) is not bytes:
        _reject(Code.INVALID_SOURCE, "source_bytes", "Immutable bytes are required.")
    if not command.source_bytes:
        _reject(Code.EMPTY_FILE, "source_bytes", "The source contains no bytes.")
    if len(command.source_bytes) > max_source_bytes:
        _reject(Code.FILE_TOO_LARGE, "source_bytes",
                "The source exceeds the configured byte limit.")
    return hashlib.sha256(command.source_bytes).hexdigest()


def verify_stored_source(identity: DatasetIdentity, source_bytes: bytes) -> None:
    """Verify resolved stored bytes, not a client assertion of identity."""
    validate_dataset_identity(identity)
    if (type(source_bytes) is not bytes or not source_bytes or
            hashlib.sha256(source_bytes).hexdigest() != identity.input_sha256.lower()):
        _reject(Code.ARTIFACT_INTEGRITY_ERROR, "source",
                "Stored source integrity verification failed.")


def validate_mapping_revision(revision: MappingRevisionIdentity) -> None:
    code = Code.MAPPING_REVISION_MISMATCH
    _instance(revision, MappingRevisionIdentity, code, "revision")
    validate_dataset_identity(revision.dataset)
    _ref(revision.mapping_id, code, "mapping_id")
    if type(revision.mapping_version) is not int or revision.mapping_version < 1:
        _reject(code, "mapping_version", "A positive integer version is required.")
    if type(revision.mapping_contract_version) is not str or revision.mapping_contract_version != "0.1.0":
        _reject(code, "mapping_contract_version", "Unsupported mapping contract version.")


@dataclass(frozen=True, slots=True, kw_only=True)
class ProposedMappingSnapshot:
    """Immutable bytes and semantic identity; no approval or V2 validation."""
    revision: MappingRevisionIdentity
    content: bytes
    fingerprint: str
    fingerprint_version: str = FINGERPRINT_VERSION


def prepare_mapping_snapshot(command: SubmitMappingCommand, *,
                             stored_dataset: DatasetIdentity,
                             stored_format: SourceFormat) -> ProposedMappingSnapshot:
    """V1 structure and source binding only; no storage or semantic validation."""
    _instance(command, SubmitMappingCommand, Code.INVALID_MAPPING, "command")
    require_same_dataset(command.dataset, stored_dataset)
    if type(stored_format) is not SourceFormat:
        _reject(Code.ARTIFACT_INTEGRITY_ERROR, "source_format",
                "Stored source format is invalid.")
    if type(command.mapping) is not EventLogMapping:
        _reject(Code.INVALID_MAPPING, "mapping", "Invalid mapping document.")
    try:
        content = snapshot_mapping(command.mapping)
        mapping = EventLogMapping.model_validate_json(content)
        fingerprint = revision_fingerprint(content)
    except (ValueError, TypeError, AttributeError):
        _reject(Code.INVALID_MAPPING, "mapping", "Invalid mapping document.")
    # Proposed status alone is not sufficient if approval metadata is injected.
    if mapping.approval.status != ApprovalStatus.PROPOSED or (
        mapping.approval.model_fields_set != {"status"}
    ):
        _reject(Code.INVALID_MAPPING, "approval",
                "Only a proposal without approval metadata can be submitted.")
    if mapping.input_sha256.lower() != stored_dataset.input_sha256.lower():
        _reject(Code.DATASET_ID_MISMATCH, "input_sha256",
                "Mapping does not match the stored dataset content.")
    if mapping.source_format != stored_format:
        _reject(Code.INVALID_MAPPING, "source_format",
                "Mapping format does not match the stored source format.")
    revision = MappingRevisionIdentity(
        dataset=stored_dataset, mapping_id=mapping.mapping_id,
        mapping_version=mapping.mapping_version,
        mapping_contract_version=mapping.schema_version,
    )
    validate_mapping_revision(revision)
    return ProposedMappingSnapshot(revision=revision, content=content,
                                   fingerprint=fingerprint)


def require_same_revision(requested: MappingRevisionIdentity,
                          stored: MappingRevisionIdentity) -> None:
    validate_mapping_revision(requested)
    validate_mapping_revision(stored)
    require_same_dataset(requested.dataset, stored.dataset)
    if (requested.mapping_id, requested.mapping_version,
            requested.mapping_contract_version) != (
            stored.mapping_id, stored.mapping_version,
            stored.mapping_contract_version):
        _reject(Code.MAPPING_REVISION_MISMATCH, "revision",
                "Mapping revision does not match the stored revision.")


def validate_authorization_command(command: AuthorizeIngestionCommand) -> None:
    _instance(command, AuthorizeIngestionCommand, Code.APPROVAL_INVALID, "command")
    validate_mapping_revision(command.revision)
    _ref(command.approval_ref, Code.APPROVAL_INVALID, "approval_ref")


def validate_analysis_command(command: CreateAnalysisCommand) -> None:
    _instance(command, CreateAnalysisCommand, Code.INVALID_SOURCE, "command")
    validate_mapping_revision(command.revision)
    _ref(command.approval_ref, Code.APPROVAL_INVALID, "approval_ref")
    _ref(command.ingestion_authorization_ref, Code.INGESTION_NOT_AUTHORIZED,
         "ingestion_authorization_ref")
    # Distinct namespaces alone do not prove independent authorization.
    if command.approval_ref == command.ingestion_authorization_ref:
        _reject(Code.INGESTION_NOT_AUTHORIZED, "ingestion_authorization_ref",
                "A separate ingestion authorization reference is required.")


def validate_analysis_ref(ref: AnalysisRef) -> None:
    _instance(ref, AnalysisRef, Code.RESULT_REVISION_MISMATCH, "analysis")
    _ref(ref.analysis_id, Code.ANALYSIS_NOT_FOUND, "analysis_id")
    if ref.result_revision is not None:
        _ref(ref.result_revision, Code.RESULT_REVISION_MISMATCH, "result_revision")


def require_utc(value: datetime) -> datetime:
    """Strict UTC instant for server-generated application records."""
    try:
        if isinstance(value, datetime) and value.utcoffset() == timedelta(0):
            return value.astimezone(timezone.utc)
    except (ValueError, OverflowError, TypeError):
        pass
    _reject(Code.ARTIFACT_INTEGRITY_ERROR, "timestamp",
            "A timezone-aware UTC timestamp is required.")


def profile_config_snapshot(source_format: SourceFormat,
                            settings: CsvParsingSettings | None = None) -> bytes:
    """Versioned parser configuration, not a parser result or an approval.

    CSV v0.1 default is explicit. Codec aliases are normalized for profile
    identity only. Mapping fingerprints retain the original Core semantics.
    """
    code = Code.SOURCE_PROFILE_INVALID
    if type(source_format) is not SourceFormat:
        _reject(code, "source_format", "Unsupported profile format.")
    payload = {"version": PROFILE_CONFIG_VERSION, "source_format": source_format.value}
    if source_format == SourceFormat.XES:
        if settings is not None:
            _reject(code, "csv", "CSV settings are not permitted for XES.")
    else:
        if settings is None:
            settings = CsvParsingSettings(encoding="utf-8", delimiter=",",
                                          quotechar='"', header=True)
        if type(settings) is not CsvParsingSettings:
            _reject(code, "csv", "Invalid CSV parsing configuration.")
        try:
            checked = CsvParsingSettings.model_validate(settings.model_dump(warnings="error"))
            encoding = codecs.lookup(checked.encoding).name
        except (ValueError, TypeError, LookupError):
            _reject(code, "csv", "Invalid CSV parsing configuration.")
        if (encoding not in SUPPORTED_ENCODINGS or
                checked.delimiter == checked.quotechar or
                checked.delimiter in "\r\n\x00" or checked.quotechar in "\r\n\x00"):
            _reject(code, "csv", "Unsupported CSV parsing configuration.")
        payload["csv"] = {"encoding": encoding, "delimiter": checked.delimiter,
                          "quotechar": checked.quotechar, "header": True}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("utf-8")


def profile_config_fingerprint(source_format: SourceFormat,
                               settings: CsvParsingSettings | None = None) -> str:
    return hashlib.sha256(profile_config_snapshot(source_format, settings)).hexdigest()
