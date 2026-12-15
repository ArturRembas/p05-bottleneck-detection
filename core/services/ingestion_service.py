"""Application orchestration for deterministic P05 ingestion.

Coordinates trusted mapping verification, separate ingestion
authorization, source reading and canonical normalization.

A successful ingestion result does not establish analytical
capabilities or authorize subsequent operational decisions.
"""

from enum import StrEnum
from typing import Self

from pydantic import ConfigDict, model_validator

from core.ingestion.mapping_validator import (
    ApprovalReader,
    MappingValidator,
)
from core.ingestion.normalizer import normalize_log
from core.ingestion.source_reader import (
    DEFAULT_MAX_SOURCE_BYTES,
    SourceReaderRegistry,
)
from core.models.common import (
    DomainModel,
    NonNegativeInteger,
)
from core.models.event_log import CanonicalEventLog
from core.models.mapping import EventLogMapping
from core.models.mapping_context import (
    VerifiedMappingContext,
    build_verified_mapping_context,
)
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)
from core.services.ingestion_authorization import (
    IngestionAuthorizer,
    check_ingestion_authorization,
)


class IngestionStage(StrEnum):
    """Terminal stage reached by an ingestion request."""

    INPUT_VALIDATION = "input_validation"

    CONFIRMATION = "confirmation"

    AUTHORIZATION = "authorization"

    SOURCE_READING = "source_reading"

    NORMALIZATION = "normalization"

    COMPLETED = "completed"


class IngestionResult(DomainModel):
    """Atomic ingestion outcome with accumulated diagnostics."""

    model_config = ConfigDict(frozen=True)

    stage: IngestionStage

    source_event_count: NonNegativeInteger | None = None

    canonical_log: CanonicalEventLog | None = None

    mapping_context: VerifiedMappingContext | None = None

    diagnostics: ValidationResult

    @property
    def is_successful(self) -> bool:

        return (
            self.stage == IngestionStage.COMPLETED
            and self.canonical_log is not None
            and self.diagnostics.is_valid
        )

    @property
    def normalized_event_count(self) -> int:

        if self.canonical_log is None:
            return 0

        return len(self.canonical_log.events)

    @model_validator(mode="after")
    def validate_consistency(self) -> Self:

        if self.stage == IngestionStage.COMPLETED:

            if self.canonical_log is None:
                raise ValueError(
                    "Completed ingestion requires a canonical log"
                )

            if not self.diagnostics.is_valid:
                raise ValueError(
                    "Completed ingestion cannot contain "
                    "blocking diagnostics"
                )

            if (
                self.source_event_count
                != len(self.canonical_log.events)
            ):
                raise ValueError(
                    "Completed ingestion must preserve "
                    "all source observations"
                )

            if self.mapping_context is not None:

                self.mapping_context.assert_matches_log(
                    self.canonical_log
                )

        else:

            if self.mapping_context is not None:
                raise ValueError(
                    "Rejected ingestion cannot return "
                    "a verified mapping context"
                )

            if self.canonical_log is not None:
                raise ValueError(
                    "Rejected ingestion cannot return "
                    "a canonical log"
                )

            if self.diagnostics.is_valid:
                raise ValueError(
                    "Rejected ingestion requires "
                    "a blocking diagnostic"
                )

            if self.stage == IngestionStage.NORMALIZATION:

                if self.source_event_count is None:
                    raise ValueError(
                        "Normalization failure requires "
                        "a known source event count"
                    )

            elif self.source_event_count is not None:

                raise ValueError(
                    "Source event count is unavailable "
                    "before successful source reading"
                )

        return self


class IngestionService:
    """Controlled application entry point for final ingestion.

    Injected providers and readers must originate from trusted
    application configuration, never from client input.

    Confirmation and authorization are evaluated for each request.
    Persistent transactions, approval consumption and concurrent
    revocation handling belong to the application integration.
    """

    def __init__(
        self,
        *,
        approval_reader: ApprovalReader,
        authorizer: IngestionAuthorizer,
        source_readers: SourceReaderRegistry,
        max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
    ) -> None:

        if (
            type(max_source_bytes) is not int
            or max_source_bytes <= 0
        ):
            raise ValueError(
                "max_source_bytes must be a positive integer"
            )

        self._max_source_bytes = max_source_bytes

        self._mapping_validator = MappingValidator(
            approval_reader
        )

        self._authorizer = authorizer

        self._source_readers = source_readers

    def ingest(
        self,
        source_bytes: bytes,
        mapping: EventLogMapping,
        *,
        authorization_ref: str,
        quality_report_ref: str,
    ) -> IngestionResult:

        issues: list[ValidationIssue] = []

        def failure(
            stage: IngestionStage,
            source_event_count: int | None = None,
        ) -> IngestionResult:

            return IngestionResult(
                stage=stage,
                source_event_count=source_event_count,
                diagnostics=ValidationResult(
                    issues=tuple(issues)
                ),
            )

        # -----------------------------------------------------
        # Preliminary input validation before hashing.
        # -----------------------------------------------------

        if not isinstance(source_bytes, bytes):

            issues.append(
                ValidationIssue(
                    code="INVALID_SOURCE_BYTES",
                    message=(
                        "The source must be an immutable "
                        "byte sequence."
                    ),
                    location=("source_bytes",),
                )
            )

            return failure(
                IngestionStage.INPUT_VALIDATION
            )

        if not source_bytes:

            issues.append(
                ValidationIssue(
                    code="EMPTY_SOURCE_BYTES",
                    message="The source contains no bytes.",
                    location=("source_bytes",),
                )
            )

            return failure(
                IngestionStage.INPUT_VALIDATION
            )

        if len(source_bytes) > self._max_source_bytes:

            issues.append(
                ValidationIssue(
                    code="SOURCE_SIZE_LIMIT_EXCEEDED",
                    message=(
                        "The source exceeds the configured "
                        "ingestion size limit."
                    ),
                    location=("source_bytes",),
                )
            )

            return failure(
                IngestionStage.INPUT_VALIDATION
            )

        # -----------------------------------------------------
        # V1 and V3: verified mapping snapshot.
        # -----------------------------------------------------

        verification = self._mapping_validator.validate(
            mapping,
            source_bytes,
        )

        issues.extend(
            verification.diagnostics.issues
        )

        if not verification.is_valid:
            return failure(
                IngestionStage.CONFIRMATION
            )

        snapshot = verification.verified_snapshot

        # Do not use the caller's mapping after verification.
        # Reconstruct the exact verified revision instead.

        verified_mapping = (
            EventLogMapping.model_validate_json(snapshot)
        )

        # -----------------------------------------------------
        # Independent ingestion authorization.
        # -----------------------------------------------------

        authorization = check_ingestion_authorization(
            self._authorizer,
            snapshot,
            authorization_ref=authorization_ref,
        )

        issues.extend(authorization.issues)

        if not authorization.is_valid:
            return failure(
                IngestionStage.AUTHORIZATION
            )

        # -----------------------------------------------------
        # Read the exact verified source using the exact
        # parsing settings contained in the verified revision.
        # -----------------------------------------------------

        try:

            reading = self._source_readers.read(
                source_bytes,
                verified_mapping.source_format,
                csv_settings=(
                    verified_mapping.transformations.csv
                ),
            )

        except MemoryError:
            raise

        except Exception:

            issues.append(
                ValidationIssue(
                    code="SOURCE_READER_INTERNAL_ERROR",
                    message=(
                        "An internal error occurred while "
                        "reading the source."
                    ),
                    location=("source_reading",),
                )
            )

            return failure(
                IngestionStage.SOURCE_READING
            )

        issues.extend(
            reading.diagnostics.issues
        )

        if not reading.is_readable:
            return failure(
                IngestionStage.SOURCE_READING
            )

        raw_log = reading.raw_log

        # -----------------------------------------------------
        # V2, per-event normalization and cross-record checks.
        # -----------------------------------------------------

        normalization = normalize_log(
            raw_log,
            verified_mapping,
            quality_report_ref=quality_report_ref,
        )

        issues.extend(
            normalization.diagnostics.issues
        )

        if not normalization.is_valid:
            return failure(
                IngestionStage.NORMALIZATION,
                source_event_count=raw_log.event_count,
            )

        # -----------------------------------------------------
        # Return the complete canonical log only after all
        # preceding checks have succeeded.
        # -----------------------------------------------------

        try:

            context = build_verified_mapping_context(
                snapshot,
                normalization.canonical_log,
            )

            return IngestionResult(
                stage=IngestionStage.COMPLETED,
                source_event_count=raw_log.event_count,
                canonical_log=normalization.canonical_log,
                mapping_context=context,
                diagnostics=ValidationResult(
                    issues=tuple(issues)
                ),
            )

        except (TypeError, ValueError):

            issues.append(
                ValidationIssue(
                    code="MAPPING_CONTEXT_BINDING_FAILED",
                    message=(
                        "The verified mapping context could "
                        "not be bound to the canonical log."
                    ),
                    location=("mapping_context",),
                )
            )

            return failure(
                IngestionStage.NORMALIZATION,
                source_event_count=raw_log.event_count,
            )
