"""WP-M2-07.4 candidate: authorized structural profiling, no normalization."""
from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from application.application_service_protocol import (
    ActorContext, ApplicationError, ApplicationErrorCode as Code,
    DatasetIdentity, DatasetProfileView, ErrorDetail, ProfileAttribute,
    RegisterDatasetCommand,
)
from application.authorization import Action, AuthorizationService, InMemoryAccessPolicy
from application.domain_validation import (
    MAX_SOURCE_BYTES, profile_config_snapshot, require_same_dataset,
    validate_registration, validate_dataset_identity,
)
from application.repository import ArtifactRepository, DatasetRecord, InMemoryArtifactRepository
from core.ingestion.source_reader import SourceReaderRegistry
from core.models.common import SourceFormat
from core.models.ingestion import RawEventLog, SourceReadResult
from core.models.mapping import CsvParsingSettings


DEFAULT_MAX_PROFILE_ATTRIBUTES = 512


def _fail(code: Code, field: str, message: str) -> None:
    raise ApplicationError(code, message, details=(
        ErrorDetail(field=field, issue=message),
    )) from None


def _config_ref(digest: str) -> str:
    return f"profile-config-sha256:{digest}"


def _check_profile_config(record: DatasetRecord) -> None:
    if record.profile.profiling_config_ref != _config_ref(record.profiling_config_sha256):
        _fail(Code.ARTIFACT_INTEGRITY_ERROR, "profiling_config_ref",
              "Stored profile configuration reference is inconsistent.")


def require_profile_config(record: DatasetRecord, *,
                           csv_settings: CsvParsingSettings | None) -> None:
    """Internal guard for the later mapping service, not an authorization check.

    No automatic reinterpretation: a different parser configuration requires
    a newly registered dataset/profile under the candidate policy.
    """
    _check_profile_config(record)
    if record.profiling_config != profile_config_snapshot(
            record.profile.source_format, csv_settings):
        _fail(Code.SOURCE_PROFILE_INVALID, "csv",
              "Mapping parser configuration differs from the stored profile.")


def _attributes(raw: RawEventLog, limit: int) -> tuple[ProfileAttribute, ...]:
    if raw.source_format == SourceFormat.CSV:
        if len(raw.csv_columns) > limit:
            _fail(Code.SOURCE_PROFILE_INVALID, "attributes",
                  "The structural profile exceeds the configured attribute limit.")
        return tuple(ProfileAttribute(scope="csv_column", name=n)
                     for n in raw.csv_columns)
    trace, event = set(), set()
    for observation in raw.records:
        trace.update(a.name for a in observation.xes_trace_attributes)
        event.update(a.name for a in observation.xes_event_attributes)
        if len(trace) + len(event) > limit:
            _fail(Code.SOURCE_PROFILE_INVALID, "attributes",
                  "The structural profile exceeds the configured attribute limit.")
    # Only names attached to actual observations are included. Empty traces
    # and log-level declarations are not sources of selectable attributes.
    return tuple(ProfileAttribute(scope="xes_trace_attribute", name=n)
                 for n in sorted(trace)) + tuple(
        ProfileAttribute(scope="xes_event_attribute", name=n)
        for n in sorted(event))


class DatasetService:
    """Candidate implementation of the two unchanged dataset protocol methods.

    A separate trusted-server method supports explicit CSV settings in local
    experiments. It is not a new public contract or an HTTP endpoint.
    Default mode creates no implicit dataset permissions. Explicit owner mode
    provisions only the fixed human workflow ACL; never an ingestion grant.
    """

    def __init__(self, *, repository: ArtifactRepository,
                 authority: AuthorizationService,
                 source_readers: SourceReaderRegistry,
                 max_source_bytes: int = MAX_SOURCE_BYTES,
                 max_profile_attributes: int = DEFAULT_MAX_PROFILE_ATTRIBUTES,
                 owner_policy: InMemoryAccessPolicy | None = None) -> None:
        for value in (max_source_bytes, max_profile_attributes):
            if type(value) is not int or value <= 0:
                raise ValueError("Invalid server profiling limit.")
        if owner_policy is not None and (type(owner_policy) is not InMemoryAccessPolicy
                                         or type(repository) is not InMemoryArtifactRepository
                                         or authority._policy is not owner_policy):
            raise ValueError("Owner provisioning requires the shared volatile policy and repository.")
        self._owner_policy = owner_policy
        self._repository = repository
        self._authority = authority
        self._readers = source_readers
        self._max_source_bytes = min(max_source_bytes, MAX_SOURCE_BYTES)
        self._max_profile_attributes = max_profile_attributes

    def register_dataset(self, command: RegisterDatasetCommand, *,
                         context: ActorContext) -> DatasetProfileView:
        return self.register_with_settings(command, context=context)

    def register_with_settings(self, command: RegisterDatasetCommand, *,
                               context: ActorContext,
                               csv_settings: CsvParsingSettings | None = None
                               ) -> DatasetProfileView:
        # Enforce registration permission before processing user input.
        session = self._authority.require_access(context, Action.REGISTER_DATASET, None)
        if self._owner_policy is not None and session.actor_kind != "human":
            _fail(Code.AUTHORIZATION_DENIED, "actor", "Owner provisioning requires a human principal.")
        digest = validate_registration(command, max_source_bytes=self._max_source_bytes)
        config = profile_config_snapshot(command.source_format, csv_settings)
        # Reconstruct the parser configuration from the exact stored bytes.
        # This also makes codec alias normalization explicit.
        settings = (CsvParsingSettings.model_validate(json.loads(config)["csv"])
                    if command.source_format == SourceFormat.CSV else None)
        try:
            result = self._readers.read(command.source_bytes, command.source_format,
                                        csv_settings=settings)
        except Exception:
            _fail(Code.INTERNAL_ERROR, "source", "Structural source reading failed.")
        if type(result) is not SourceReadResult:
            _fail(Code.INTERNAL_ERROR, "source", "Invalid structural reader response.")
        if not result.is_readable:
            _fail(Code.SOURCE_PROFILE_INVALID, "source",
                  "The source cannot be profiled with the selected configuration.")
        raw = result.raw_log
        if (type(raw) is not RawEventLog or raw.input_sha256.lower() != digest
                or raw.source_format != command.source_format):
            _fail(Code.ARTIFACT_INTEGRITY_ERROR, "source",
                  "Structural reader returned inconsistent source identity.")
        # Deliberate candidate restriction: no usable empty event log profile.
        if not raw.records:
            _fail(Code.SOURCE_PROFILE_INVALID, "source",
                  "The source contains no event observations.")
        attributes = _attributes(raw, self._max_profile_attributes)
        config_hash = hashlib.sha256(config).hexdigest()
        profile = DatasetProfileView(
            identity=DatasetIdentity(dataset_id=f"dataset-{uuid4().hex}",
                                     input_sha256=digest),
            source_format=command.source_format,
            profile_ref=f"profile-{uuid4().hex}",
            attributes=attributes,
            profiling_config_ref=_config_ref(config_hash),
        )
        record = DatasetRecord(profile=profile, source_bytes=command.source_bytes,
                               profiling_config=config, profiling_config_sha256=config_hash)
        # Re-check after potentially expensive parsing, before publication.
        session = self._authority.require_access(context, Action.REGISTER_DATASET, None)
        if self._owner_policy is not None:
            return self._owner_policy.publish_owned_dataset(
                session, record, repository=self._repository).profile
        return self._repository.save_dataset(record).profile

    def get_dataset_profile(self, dataset: DatasetIdentity, *,
                            context: ActorContext) -> DatasetProfileView:
        validate_dataset_identity(dataset)
        self._authority.require_access(context, Action.READ_PROFILE, dataset)
        record = self._repository.get_dataset(dataset)
        require_same_dataset(dataset, record.profile.identity)
        _check_profile_config(record)
        self._authority.require_access(context, Action.READ_PROFILE, dataset)
        return record.profile
