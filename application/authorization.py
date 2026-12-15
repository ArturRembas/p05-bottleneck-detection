"""WP-M2-07.3 candidate: trusted server-side identity and ingestion authority.

Administrative provisioning is internal only; ActorContext is not a credential.
Volatile demo state, no production authentication or distributed transactions.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from threading import RLock
from typing import Callable, Iterator, Protocol
from uuid import uuid4

from application.application_service_protocol import (
    ActorContext, ApplicationError, ApplicationErrorCode as Code,
    AuthorizeIngestionCommand, CreateAnalysisCommand, DatasetIdentity, ErrorDetail,
    IngestionAuthorizationView, MappingConfirmationView, MappingDraftRef,
    MappingRevisionIdentity,
)
from application.domain_validation import (
    require_same_revision, require_utc, validate_actor_context,
    validate_analysis_command, validate_authorization_command,
    validate_dataset_identity, validate_mapping_revision,
)
from application.repository import (AnalysisSnapshot, ArtifactRepository, DatasetRecord,
                                    InMemoryArtifactRepository, MappingRecord)
from application.resource_limits import RetentionLimits, require_capacity
from core.ingestion.mapping_semantics import validate_mapping_semantics
from core.ingestion.mapping_validator import TrustedApprovalRecord
from core.ingestion.source_reader import SourceReaderRegistry
from core.models.mapping import EventLogMapping
from core.models.mapping_revision import revision_fingerprint, snapshot_mapping
from core.services.ingestion_authorization import IngestionAuthorizationRequest


def _fail(code: Code, message: str) -> None:
    raise ApplicationError(code, message, details=(ErrorDetail(issue=message),)) from None


def _ref(value: object) -> bool:
    return type(value) is str and bool(value.strip())


def _dataset_key(dataset: DatasetIdentity) -> tuple[str, str]:
    validate_dataset_identity(dataset)
    return dataset.dataset_id, dataset.input_sha256.lower()


class Action(StrEnum):
    REGISTER_DATASET = "register_dataset"
    READ_PROFILE = "read_profile"
    SUBMIT_MAPPING = "submit_mapping"
    READ_MAPPING = "read_mapping"
    CONFIRM_MAPPING = "confirm_mapping"
    AUTHORIZE_INGESTION = "authorize_ingestion"
    EXECUTE_ANALYSIS = "execute_analysis"
    READ_ANALYSIS = "read_analysis"
    READ_EVIDENCE = "read_evidence"


@dataclass(frozen=True, slots=True, kw_only=True)
class Session:
    authentication_ref: str
    actor_ref: str
    actor_kind: str
    expires_at: datetime


class IdentityProvider(Protocol):
    def resolve(self, authentication_ref: str) -> Session | None: ...


class AccessPolicy(Protocol):
    def permits(self, session: Session, action: Action, dataset: DatasetIdentity | None) -> bool: ...


class InMemoryIdentityProvider:
    """Trusted demo bootstrap only. References must never be accepted as credentials."""
    def __init__(self, *, retention_limits: RetentionLimits = RetentionLimits()) -> None:
        self._lock = RLock()
        self._limits = retention_limits
        self._decision_active = False
        self._sessions: dict[str, Session | None] = {}

    def provision(self, session: Session) -> None:
        if (type(session) is not Session or not _ref(session.authentication_ref)
                or not _ref(session.actor_ref) or type(session.actor_kind) is not str
                or session.actor_kind not in ("human", "service", "agent")):
            raise ValueError("Invalid trusted session configuration.")
        require_utc(session.expires_at)
        with self._lock:
            if self._decision_active:
                _fail(Code.AUTHORIZATION_CHECK_FAILED, "Reentrant authorization mutation is not supported.")
            if session.authentication_ref in self._sessions:
                raise ValueError("Session reference already allocated.")
            require_capacity(len(self._sessions), 1, self._limits.max_sessions)
            self._sessions[session.authentication_ref] = session

    def revoke(self, authentication_ref: str) -> None:
        with self._lock:
            if self._decision_active:
                _fail(Code.AUTHORIZATION_CHECK_FAILED, "Reentrant authorization mutation is not supported.")
            if authentication_ref in self._sessions:
                self._sessions[authentication_ref] = None

    def resolve(self, authentication_ref: str) -> Session | None:
        with self._lock:
            return self._sessions.get(authentication_ref)


# Explicit owner workflow policy. New Action members never inherit access.
OWNER_WORKFLOW_ACTIONS = (
    Action.READ_PROFILE, Action.SUBMIT_MAPPING, Action.READ_MAPPING,
    Action.CONFIRM_MAPPING, Action.AUTHORIZE_INGESTION, Action.EXECUTE_ANALYSIS,
    Action.READ_ANALYSIS, Action.READ_EVIDENCE,
)


class InMemoryAccessPolicy:
    """Explicit principal/action/dataset ACL. No implicit ownership or wildcards."""
    def __init__(self, *, retention_limits: RetentionLimits = RetentionLimits()) -> None:
        self._lock = RLock()
        self._limits = retention_limits
        self._decision_active = False
        self._allowed: set[tuple] = set()

    @staticmethod
    def _key(actor_ref: str, actor_kind: str, action: Action,
             dataset: DatasetIdentity | None) -> tuple:
        if (not _ref(actor_ref) or type(actor_kind) is not str or actor_kind not in
                ("human", "service", "agent") or type(action) is not Action):
            raise ValueError("Invalid trusted access configuration.")
        if (dataset is None) != (action is Action.REGISTER_DATASET):
            raise ValueError("Permission must have the appropriate dataset scope.")
        return actor_ref, actor_kind, action, None if dataset is None else _dataset_key(dataset)

    def allow(self, actor_ref: str, actor_kind: str, action: Action,
              dataset: DatasetIdentity | None) -> None:
        with self._lock:
            if self._decision_active:
                _fail(Code.AUTHORIZATION_CHECK_FAILED, "Reentrant authorization mutation is not supported.")
            key = self._key(actor_ref, actor_kind, action, dataset)
            require_capacity(len(self._allowed), int(key not in self._allowed), self._limits.max_permissions)
            self._allowed.add(key)

    def deny(self, actor_ref: str, actor_kind: str, action: Action,
             dataset: DatasetIdentity | None) -> None:
        with self._lock:
            if self._decision_active:
                _fail(Code.AUTHORIZATION_CHECK_FAILED, "Reentrant authorization mutation is not supported.")
            self._allowed.discard(self._key(actor_ref, actor_kind, action, dataset))

    def permits(self, session: Session, action: Action, dataset: DatasetIdentity | None) -> bool:
        with self._lock:
            return self._key(session.actor_ref, session.actor_kind, action, dataset) in self._allowed


    def publish_owned_dataset(self, session: Session, record: DatasetRecord, *,
                              repository: InMemoryArtifactRepository) -> DatasetRecord:
        """Trusted, opt-in single-process registration publication.

        The caller must have authenticated the session immediately before this
        operation. The ACL lock serializes registration permission changes and
        visibility of the owner ACL. Repository rejects all duplicate identities.
        No cross-provider session-revocation transaction is claimed here.
        """
        if type(session) is not Session or session.actor_kind != "human":
            _fail(Code.AUTHORIZATION_DENIED, "Owner provisioning requires a human principal.")
        if type(repository) is not InMemoryArtifactRepository:
            raise ValueError("Owner provisioning requires the supported volatile repository.")
        with self._lock:
            if self._decision_active:
                _fail(Code.AUTHORIZATION_CHECK_FAILED, "Reentrant authorization mutation is not supported.")
            if not self.permits(session, Action.REGISTER_DATASET, None):
                _fail(Code.AUTHORIZATION_DENIED, "Access to this operation is denied.")
            keys = {self._key(session.actor_ref, session.actor_kind, action,
                              record.profile.identity) for action in OWNER_WORKFLOW_ACTIONS}
            # Prepare the ACL update before storage. On an ordinary save failure
            # no permissions are added. No repository reads occur after save.
            require_capacity(len(self._allowed), len(keys - self._allowed), self._limits.max_permissions)
            updated = self._allowed | keys
            stored = repository.save_dataset(record)
            self._allowed = updated
            return stored


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalEntry:
    draft: MappingDraftRef
    core_record: TrustedApprovalRecord
    confirmed_bytes: bytes


@dataclass(frozen=True, slots=True, kw_only=True)
class GrantEntry:
    revision: MappingRevisionIdentity
    core_request: IngestionAuthorizationRequest
    actor_ref: str
    actor_kind: str
    authentication_ref: str
    expires_at: datetime
    revoked: bool = False


class AuthorizationService:
    """Coordinates trusted policy, exact revision approval and separate grants.

    Authority operations are internal, not public REST endpoints. No grant is
    issued as a side effect of confirmation. Scope checks precede resource reads.
    """
    def __init__(self, *, repository: ArtifactRepository, identities: IdentityProvider,
                 policy: AccessPolicy, source_readers: SourceReaderRegistry,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 grant_ttl: timedelta = timedelta(minutes=15),
                 retention_limits: RetentionLimits = RetentionLimits()) -> None:
        if type(grant_ttl) is not timedelta or grant_ttl <= timedelta(0) or grant_ttl > timedelta(hours=24):
            raise ValueError("Invalid ingestion grant lifetime.")
        self._repository, self._identities, self._policy = repository, identities, policy
        self._readers, self._clock, self._ttl = source_readers, clock, grant_ttl
        self._lock = RLock()
        self._decision_active = False
        self._approvals: dict[str, ApprovalEntry] = {}
        self._grants: dict[str, GrantEntry] = {}
        self._limits = retention_limits
        self._approval_bytes = 0

    @contextmanager
    def coordinated_decision(self, *, repository: ArtifactRepository) -> Iterator[None]:
        """Internal short decision boundary for the supported volatile runtime.

        Lock order: authority -> identity -> ACL -> repository (when needed).
        Mutations from other threads wait; reentrant trusted mutations fail closed.
        No mining, parsing, report construction or response transmission here.
        Custom providers need a separately designed coordination contract.
        """
        if (type(self._identities) is not InMemoryIdentityProvider
                or type(self._policy) is not InMemoryAccessPolicy
                or type(repository) is not InMemoryArtifactRepository
                or repository is not self._repository):
            _fail(Code.AUTHORIZATION_CHECK_FAILED, "Coordinated authorization requires supported shared providers.")
        with self._lock, self._identities._lock, self._policy._lock:
            participants = (self, self._identities, self._policy)
            if any(p._decision_active for p in participants):
                _fail(Code.AUTHORIZATION_CHECK_FAILED, "Nested authorization decision is not supported.")
            for p in participants:
                p._decision_active = True
            try:
                yield
            finally:
                for p in participants:
                    p._decision_active = False

    def commit_authorized_analysis(self, snapshot: AnalysisSnapshot, *,
                                   context: ActorContext,
                                   repository: ArtifactRepository) -> AnalysisSnapshot:
        """Authorize and publish under the same local revocation boundary.

        The grant and session must be valid at the final decision. Expiration
        after that decision does not cancel the accepted publication. Concurrent
        explicit revocation cannot complete between this decision and commit.
        """
        with self.coordinated_decision(repository=repository):
            command = snapshot.command
            self.require_access(context, Action.READ_ANALYSIS, command.revision.dataset)
            self.recheck_execution(command, context=context)
            return repository.commit_analysis(snapshot)

    def _now(self) -> datetime:
        try:
            return require_utc(self._clock())
        except Exception:
            _fail(Code.AUTHORIZATION_CHECK_FAILED, "Trusted clock unavailable.")

    def authenticate(self, context: ActorContext) -> Session:
        validate_actor_context(context)
        try:
            session = self._identities.resolve(context.authentication_ref)
            if session is not None:
                if type(session) is not Session:
                    raise ValueError("Invalid session provider response")
                require_utc(session.expires_at)
        except Exception:
            _fail(Code.AUTHORIZATION_CHECK_FAILED, "Identity verification failed.")
        if (session is None or session.authentication_ref != context.authentication_ref
                or session.actor_ref != context.actor_ref or session.actor_kind != context.actor_kind
                or session.expires_at <= self._now()):
            _fail(Code.AUTHENTICATION_REQUIRED, "An active trusted identity is required.")
        return session

    def require_access(self, context: ActorContext, action: Action,
                       dataset: DatasetIdentity | None) -> Session:
        session = self.authenticate(context)
        if type(action) is not Action or (dataset is None) != (action is Action.REGISTER_DATASET):
            _fail(Code.AUTHORIZATION_DENIED, "Invalid access scope.")
        if dataset is not None:
            validate_dataset_identity(dataset)
        # Human-only actions remain human-only even if an ACL is misconfigured.
        if action in (Action.CONFIRM_MAPPING, Action.AUTHORIZE_INGESTION) and session.actor_kind != "human":
            _fail(Code.AUTHORIZATION_DENIED, "An explicit human decision is required.")
        try:
            allowed = self._policy.permits(session, action, dataset)
        except Exception:
            _fail(Code.AUTHORIZATION_CHECK_FAILED, "Access policy verification failed.")
        if allowed is not True:
            _fail(Code.AUTHORIZATION_DENIED, "Access to this operation is denied.")
        return session

    def _draft(self, revision: MappingRevisionIdentity) -> MappingRecord:
        record = self._repository.get_mapping(revision)
        require_same_revision(revision, record.snapshot.revision)
        return record

    def confirm_mapping(self, revision: MappingRevisionIdentity, *, context: ActorContext) -> MappingConfirmationView:
        validate_mapping_revision(revision)
        self.require_access(context, Action.CONFIRM_MAPPING, revision.dataset)
        record = self._draft(revision)
        dataset = self._repository.get_dataset(record.snapshot.revision.dataset)
        mapping = EventLogMapping.model_validate_json(record.snapshot.content)
        # V2: parse the actual bytes using the exact mapping configuration.
        try:
            parsed = self._readers.read(dataset.source_bytes, mapping.source_format,
                                        csv_settings=mapping.transformations.csv)
            if not parsed.is_readable or validate_mapping_semantics(parsed.raw_log, mapping).is_valid is not True:
                _fail(Code.INVALID_MAPPING, "Mapping does not pass semantic validation.")
        except ApplicationError:
            raise
        except Exception:
            _fail(Code.AUTHORIZATION_CHECK_FAILED, "Mapping verification failed.")
        with self._lock:
            if self._decision_active:
                _fail(Code.AUTHORIZATION_CHECK_FAILED, "Reentrant authorization mutation is not supported.")
            session = self.require_access(context, Action.CONFIRM_MAPPING, revision.dataset)
            # The repository prohibits revisions from being overwritten.
            ref = f"approval-{uuid4().hex}"
            if ref in self._approvals:
                _fail(Code.INTERNAL_ERROR, "Approval reference collision.")
            now = self._now()
            snap = record.snapshot
            core_record = TrustedApprovalRecord(approval_ref=ref, mapping_id=mapping.mapping_id,
                mapping_version=mapping.mapping_version, input_sha256=mapping.input_sha256,
                fingerprint_version=snap.fingerprint_version, revision_fingerprint=snap.fingerprint,
                actor_ref=session.actor_ref, confirmed_at=now, status="active")
            payload = mapping.to_contract_dict()
            payload["approval"] = dict(status="confirmed", approval_ref=ref,
                mapping_id=mapping.mapping_id, mapping_version=mapping.mapping_version,
                input_sha256=mapping.input_sha256, actor_ref=session.actor_ref, confirmed_at=now)
            content = snapshot_mapping(EventLogMapping.model_validate(payload))
            if revision_fingerprint(content) != snap.fingerprint:
                _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Confirmation changed the mapping revision.")
            draft = MappingDraftRef(revision=snap.revision, mapping_document_ref=record.document_ref,
                fingerprint_version=snap.fingerprint_version, revision_fingerprint=snap.fingerprint)
            entry = ApprovalEntry(draft=draft, core_record=core_record, confirmed_bytes=content)
            require_capacity(len(self._approvals), 1, self._limits.max_approvals)
            require_capacity(self._approval_bytes, len(content), self._limits.max_approval_bytes)
            self._approvals[ref] = entry
            self._approval_bytes += len(content)
            return MappingConfirmationView(draft=draft, approval_ref=ref,
                actor_ref=session.actor_ref, confirmed_at=now)

    def _active_approval(self, revision: MappingRevisionIdentity, ref: str) -> ApprovalEntry:
        entry = self._approvals.get(ref)
        if entry is None or entry.core_record.status != "active":
            _fail(Code.APPROVAL_INVALID, "Active mapping approval required.")
        try:
            require_same_revision(revision, entry.draft.revision)
        except ApplicationError:
            _fail(Code.APPROVAL_INVALID, "Approval does not match this revision.")
        record = self._draft(revision)
        if (record.document_ref != entry.draft.mapping_document_ref
                or record.snapshot.fingerprint != entry.core_record.revision_fingerprint
                or revision_fingerprint(entry.confirmed_bytes) != record.snapshot.fingerprint):
            _fail(Code.ARTIFACT_INTEGRITY_ERROR, "Stored approval binding is inconsistent.")
        return entry

    def request_ingestion_authorization(self, command: AuthorizeIngestionCommand, *,
                                        context: ActorContext) -> IngestionAuthorizationView:
        validate_authorization_command(command)
        with self._lock:
            if self._decision_active:
                _fail(Code.AUTHORIZATION_CHECK_FAILED, "Reentrant authorization mutation is not supported.")
            session = self.require_access(context, Action.AUTHORIZE_INGESTION, command.revision.dataset)
            self.require_access(context, Action.EXECUTE_ANALYSIS, command.revision.dataset)
            entry = self._active_approval(command.revision, command.approval_ref)
            # Initial demo policy: same human confirms, grants and executes.
            if entry.core_record.actor_ref != session.actor_ref:
                _fail(Code.AUTHORIZATION_DENIED, "Cross-actor grants require a separately agreed policy.")
            ref = f"grant-{uuid4().hex}"
            if ref in self._grants:
                _fail(Code.INTERNAL_ERROR, "Grant reference collision.")
            mapping = EventLogMapping.model_validate_json(entry.confirmed_bytes)
            expected = IngestionAuthorizationRequest(authorization_ref=ref,
                input_sha256=mapping.input_sha256.lower(), source_format=mapping.source_format,
                mapping_id=mapping.mapping_id, mapping_version=mapping.mapping_version,
                fingerprint_version=entry.core_record.fingerprint_version,
                revision_fingerprint=entry.core_record.revision_fingerprint, approval_ref=command.approval_ref)
            expires = min(self._now() + self._ttl, session.expires_at)
            if expires <= self._now():
                _fail(Code.AUTHENTICATION_REQUIRED, "Session is no longer active.")
            require_capacity(len(self._grants), 1, self._limits.max_grants)
            self._grants[ref] = GrantEntry(revision=entry.draft.revision, core_request=expected,
                actor_ref=session.actor_ref, actor_kind=session.actor_kind,
                authentication_ref=session.authentication_ref, expires_at=expires)
            return IngestionAuthorizationView(revision=entry.draft.revision, approval_ref=command.approval_ref,
                ingestion_authorization_ref=ref, revision_fingerprint=entry.core_record.revision_fingerprint)

    def _check_execution(self, command: CreateAnalysisCommand, context: ActorContext) -> tuple[ApprovalEntry, GrantEntry]:
        validate_analysis_command(command)
        session = self.require_access(context, Action.EXECUTE_ANALYSIS, command.revision.dataset)
        grant = self._grants.get(command.ingestion_authorization_ref)
        if (grant is None or grant.revoked or grant.expires_at <= self._now()
                or (grant.actor_ref, grant.actor_kind, grant.authentication_ref) !=
                   (session.actor_ref, session.actor_kind, session.authentication_ref)
                or grant.core_request.approval_ref != command.approval_ref):
            _fail(Code.INGESTION_NOT_AUTHORIZED, "Active ingestion authorization required.")
        try:
            require_same_revision(command.revision, grant.revision)
        except ApplicationError:
            _fail(Code.INGESTION_NOT_AUTHORIZED, "Grant does not match this revision.")
        approval = self._active_approval(command.revision, command.approval_ref)
        if approval.core_record.revision_fingerprint != grant.core_request.revision_fingerprint:
            _fail(Code.INGESTION_NOT_AUTHORIZED, "Grant does not match the approval.")
        return approval, grant

    def prepare_ingestion(self, command: CreateAnalysisCommand, *, context: ActorContext) -> IngestionBinding:
        with self._lock:
            approval, _ = self._check_execution(command, context)
            source = self._repository.get_dataset(approval.draft.revision.dataset).source_bytes
            return IngestionBinding(source_bytes=source, confirmed_bytes=approval.confirmed_bytes,
                authority=self, command=command, context=context)

    def recheck_execution(self, command: CreateAnalysisCommand, *, context: ActorContext) -> None:
        """Admission check; orchestrator must also call before committing a result."""
        with self._lock:
            self._check_execution(command, context)

    def revoke_approval(self, approval_ref: str) -> None:
        """Trusted administrative operation only, never mount as a public route."""
        with self._lock:
            if self._decision_active:
                _fail(Code.AUTHORIZATION_CHECK_FAILED, "Reentrant authorization mutation is not supported.")
            entry = self._approvals.get(approval_ref)
            if entry is not None:
                updated = TrustedApprovalRecord.model_validate({**entry.core_record.model_dump(), "status": "revoked"})
                self._approvals[approval_ref] = replace(entry, core_record=updated)

    def revoke_grant(self, grant_ref: str) -> None:
        """Trusted administrative operation only."""
        with self._lock:
            if self._decision_active:
                _fail(Code.AUTHORIZATION_CHECK_FAILED, "Reentrant authorization mutation is not supported.")
            entry = self._grants.get(grant_ref)
            if entry is not None:
                self._grants[grant_ref] = replace(entry, revoked=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class IngestionBinding:
    """Request-scoped adapter implementing both original Core provider ports.

    No authority is derived from the mapping passed to the Core. The actual
    provider calls recheck the independent records, session and execution ACL.
    """
    source_bytes: bytes
    confirmed_bytes: bytes
    authority: AuthorizationService
    command: CreateAnalysisCommand
    context: ActorContext

    def confirmed_mapping(self) -> EventLogMapping:
        return EventLogMapping.model_validate_json(self.confirmed_bytes)

    def get_approval(self, approval_ref: str) -> TrustedApprovalRecord | None:
        if approval_ref != self.command.approval_ref:
            return None
        try:
            with self.authority._lock:
                approval, _ = self.authority._check_execution(self.command, self.context)
                # Defensive copy, never return the authoritative stored object.
                return TrustedApprovalRecord.model_validate(approval.core_record.model_dump())
        except ApplicationError:
            return None

    def is_authorized(self, request: IngestionAuthorizationRequest) -> bool:
        if type(request) is not IngestionAuthorizationRequest:
            return False
        try:
            checked = IngestionAuthorizationRequest.model_validate(request.model_dump(warnings="error"))
            with self.authority._lock:
                _, grant = self.authority._check_execution(self.command, self.context)
                return checked == grant.core_request
        except (ApplicationError, ValueError, TypeError):
            return False
