"""WP-M2-07.5 candidate: immutable mapping staging, review and human gates.

Resource scope is resolved by the repository before source access.
Every read/write is subject to trusted authorization.
"""
from __future__ import annotations

from threading import RLock
from uuid import uuid4

from application.application_service_protocol import (
    ActorContext, ApplicationError, ApplicationErrorCode as Code,
    AuthorizeIngestionCommand, DatasetIdentity, ErrorDetail,
    IngestionAuthorizationView, MappingConfirmationView, MappingDraftRef,
    MappingProposalView, MappingRevisionIdentity, SubmitMappingCommand,
)
from application.authorization import Action, AuthorizationService
from application.dataset_service import require_profile_config
from application.domain_validation import (
    prepare_mapping_snapshot, require_same_dataset, require_same_revision,
    validate_authorization_command, validate_dataset_identity, validate_mapping_revision,
)
from application.repository import ArtifactRepository, DatasetRecord, MappingRecord
from core.ingestion.mapping_semantics import validate_mapping_semantics
from core.ingestion.source_reader import SourceReaderRegistry
from core.models.ingestion import RawEventLog, SourceReadResult
from core.models.mapping import EventLogMapping
from core.models.validation import ValidationResult


def _fail(code: Code, message: str, *, field: str | None = None) -> None:
    raise ApplicationError(code, message, details=(ErrorDetail(issue=message, field=field),)) from None


def _draft(record: MappingRecord) -> MappingDraftRef:
    snap = record.snapshot
    return MappingDraftRef(revision=snap.revision, mapping_document_ref=record.document_ref,
                           fingerprint_version=snap.fingerprint_version,
                           revision_fingerprint=snap.fingerprint)


class MappingService:
    """The five mapping/grant operations of the unchanged application protocol.

    Submission is V1 + source/profile binding, not V2 acceptance. Proposal and
    review both revalidate V2. Confirmation delegates the actual trusted human
    decision and V2 recheck to the existing authority. No LLM is invoked here.
    """
    def __init__(self, *, repository: ArtifactRepository, authority: AuthorizationService,
                 source_readers: SourceReaderRegistry) -> None:
        self._repository = repository
        self._authority = authority
        self._readers = source_readers
        self._lock = RLock()

    def _dataset(self, identity: DatasetIdentity) -> DatasetRecord:
        record = self._repository.get_dataset(identity)
        require_same_dataset(identity, record.profile.identity)
        return record

    def _mapping(self, record: MappingRecord, dataset: DatasetRecord) -> EventLogMapping:
        require_same_dataset(record.snapshot.revision.dataset, dataset.profile.identity)
        try:
            mapping = EventLogMapping.model_validate_json(record.snapshot.content)
            checked = prepare_mapping_snapshot(
                SubmitMappingCommand(dataset=dataset.profile.identity, mapping=mapping),
                stored_dataset=dataset.profile.identity, stored_format=dataset.profile.source_format)
        except (ValueError, TypeError, ApplicationError):
            _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Stored mapping is inconsistent.")
        if checked != record.snapshot:
            _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Stored mapping snapshot is inconsistent.")
        require_profile_config(dataset, csv_settings=mapping.transformations.csv)
        return mapping

    def submit_mapping(self, command: SubmitMappingCommand, *, context: ActorContext) -> MappingDraftRef:
        self._authority.authenticate(context)
        if type(command) is not SubmitMappingCommand:
            _fail(Code.INVALID_MAPPING, "Invalid mapping submission.")
        validate_dataset_identity(command.dataset)
        self._authority.require_access(context, Action.SUBMIT_MAPPING, command.dataset)
        dataset = self._dataset(command.dataset)
        snap = prepare_mapping_snapshot(command, stored_dataset=dataset.profile.identity,
                                        stored_format=dataset.profile.source_format)
        mapping = EventLogMapping.model_validate_json(snap.content)
        require_profile_config(dataset, csv_settings=mapping.transformations.csv)
        with self._lock:
            try:
                existing = self._repository.get_mapping(snap.revision)
            except ApplicationError as exc:
                if exc.code != Code.MAPPING_REVISION_NOT_FOUND:
                    raise
                existing = None
            if existing is not None:
                if existing.snapshot != snap:
                    _fail(Code.MAPPING_REVISION_MISMATCH, "Mapping revision already exists.")
                record = existing
            else:
                record = MappingRecord(document_ref=f"mapping-document-{uuid4().hex}", snapshot=snap)
            self._authority.require_access(context, Action.SUBMIT_MAPPING, dataset.profile.identity)
            try:
                stored = self._repository.save_mapping(record)
                if stored != record:
                    _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Stored mapping differs from the submitted revision.")
            except ApplicationError as exc:
                if exc.code != Code.MAPPING_REVISION_MISMATCH:
                    raise
                # A second service may have won the repository commit race.
                stored = self._repository.get_mapping(snap.revision)
                if stored.snapshot != snap:
                    raise
            if stored.snapshot != snap:
                _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Stored mapping differs from the submitted revision.")
            self._authority.require_access(context, Action.SUBMIT_MAPPING, dataset.profile.identity)
            return _draft(stored)

    def _review(self, dataset_id: str, mapping_document_ref: str, *, context: ActorContext) -> MappingProposalView:
        self._authority.authenticate(context)
        if any(type(x) is not str or not x.strip() for x in (dataset_id, mapping_document_ref)):
            _fail(Code.MAPPING_DOCUMENT_NOT_FOUND, "Mapping document not found.")
        try:
            identity = self._repository.resolve_dataset_identity(dataset_id)
            self._authority.require_access(context, Action.READ_MAPPING, identity)
        except ApplicationError as exc:
            if exc.code in (Code.DATASET_NOT_FOUND, Code.AUTHORIZATION_DENIED):
                _fail(Code.MAPPING_DOCUMENT_NOT_FOUND, "Mapping document not found.")
            raise
        dataset = self._dataset(identity)
        try:
            record = self._repository.get_mapping_document(identity, mapping_document_ref)
        except ApplicationError as exc:
            if exc.code == Code.MAPPING_DOCUMENT_NOT_FOUND:
                _fail(Code.MAPPING_DOCUMENT_NOT_FOUND, "Mapping document not found.")
            raise
        if record.document_ref != mapping_document_ref:
            _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Stored mapping document reference is inconsistent.")
        mapping = self._mapping(record, dataset)
        try:
            parsed = self._readers.read(dataset.source_bytes, mapping.source_format,
                                        csv_settings=mapping.transformations.csv)
        except Exception:
            _fail(Code.INTERNAL_ERROR, "Mapping source verification failed.")
        if type(parsed) is not SourceReadResult:
            _fail(Code.INTERNAL_ERROR, "Invalid structural reader response.")
        if not parsed.is_readable:
            _fail(Code.INVALID_SOURCE, "Stored source cannot be read with its mapping configuration.")
        raw = parsed.raw_log
        if (type(raw) is not RawEventLog or raw.input_sha256.lower() != identity.input_sha256.lower()
                or raw.source_format != dataset.profile.source_format):
            _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Structural reader returned inconsistent source identity.")
        try:
            diagnostics = validate_mapping_semantics(raw, mapping)
        except Exception:
            _fail(Code.INTERNAL_ERROR, "Mapping semantic verification failed.")
        if type(diagnostics) is not ValidationResult:
            _fail(Code.INTERNAL_ERROR, "Invalid semantic validation response.")
        try:
            self._authority.require_access(context, Action.READ_MAPPING, identity)
        except ApplicationError as exc:
            if exc.code == Code.AUTHORIZATION_DENIED:
                _fail(Code.MAPPING_DOCUMENT_NOT_FOUND, "Mapping document not found.")
            raise
        if not diagnostics.is_valid:
            # Core V2 uses fixed messages and canonical field locations. Never
            # return reader diagnostics or exception text containing raw values.
            raise ApplicationError(Code.INVALID_MAPPING, "Mapping does not pass semantic validation.",
                details=tuple(ErrorDetail(issue=i.message, field=".".join(map(str, i.location)) or None,
                                          diagnostic_code=i.code) for i in diagnostics.errors))
        return MappingProposalView(draft=_draft(record), mapping=mapping, diagnostics=diagnostics)

    def propose_mapping(self, dataset_id: str, mapping_document_ref: str, *,
                        context: ActorContext) -> MappingProposalView:
        return self._review(dataset_id, mapping_document_ref, context=context)

    def get_mapping_document(self, dataset_id: str, mapping_document_ref: str, *,
                             context: ActorContext) -> MappingProposalView:
        return self._review(dataset_id, mapping_document_ref, context=context)

    def _bound_revision(self, revision: MappingRevisionIdentity) -> MappingRecord:
        validate_mapping_revision(revision)
        dataset = self._dataset(revision.dataset)
        record = self._repository.get_mapping(revision)
        require_same_revision(revision, record.snapshot.revision)
        self._mapping(record, dataset)
        return record

    def confirm_mapping(self, revision: MappingRevisionIdentity, *, context: ActorContext) -> MappingConfirmationView:
        self._authority.authenticate(context)
        validate_mapping_revision(revision)
        self._authority.require_access(context, Action.CONFIRM_MAPPING, revision.dataset)
        self._authority.require_access(context, Action.READ_MAPPING, revision.dataset)
        self._bound_revision(revision)
        # Authority independently rechecks source semantics, human identity,
        # permission and the exact fingerprint before issuing the approval.
        return self._authority.confirm_mapping(revision, context=context)

    def request_ingestion_authorization(self, command: AuthorizeIngestionCommand, *,
                                        context: ActorContext) -> IngestionAuthorizationView:
        self._authority.authenticate(context)
        validate_authorization_command(command)
        self._authority.require_access(context, Action.AUTHORIZE_INGESTION, command.revision.dataset)
        self._authority.require_access(context, Action.EXECUTE_ANALYSIS, command.revision.dataset)
        self._bound_revision(command.revision)
        return self._authority.request_ingestion_authorization(command, context=context)
