"""Common source-reader interface and deterministic dispatch.

Source reading does not establish semantic validity,
trusted mapping confirmation or ingestion authorization.
"""

import hashlib

from collections.abc import Mapping
from typing import Protocol

from core.models.common import SourceFormat
from core.models.ingestion import SourceReadResult
from core.models.mapping import CsvParsingSettings
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)


DEFAULT_MAX_SOURCE_BYTES = 50 * 1024 * 1024


def source_read_failure(
    code: str,
    message: str,
    location: tuple[str | int, ...] = (),
) -> SourceReadResult:
    """Construct a blocking source-reading diagnostic."""

    return SourceReadResult(
        diagnostics=ValidationResult(
            issues=(
                ValidationIssue(
                    code=code,
                    message=message,
                    location=location,
                ),
            ),
        ),
    )


class SourceReader(Protocol):
    """Common contract implemented by concrete source readers."""

    def read(
        self,
        source_bytes: bytes,
        *,
        csv_settings: CsvParsingSettings | None = None,
    ) -> SourceReadResult:
        """Read source observations without semantic normalization."""
        ...


class SourceReaderRegistry:
    """Dispatch source reading according to a declared format."""

    def __init__(
        self,
        readers: Mapping[SourceFormat, SourceReader],
        *,
        max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
    ) -> None:

        if type(max_source_bytes) is not int or max_source_bytes <= 0:
            raise ValueError(
                "max_source_bytes must be a positive integer"
            )

        self._readers = dict(readers)
        self._max_source_bytes = max_source_bytes

    def read(
        self,
        source_bytes: bytes,
        source_format: SourceFormat | str,
        *,
        csv_settings: CsvParsingSettings | None = None,
    ) -> SourceReadResult:

        # Validate the immutable source representation.

        if not isinstance(source_bytes, bytes):
            return source_read_failure(
                "INVALID_SOURCE_BYTES",
                "The source must be an immutable byte sequence.",
            )

        if not source_bytes:
            return source_read_failure(
                "EMPTY_SOURCE_BYTES",
                "The source contains no bytes.",
            )

        if len(source_bytes) > self._max_source_bytes:
            return source_read_failure(
                "SOURCE_SIZE_LIMIT_EXCEEDED",
                "The source exceeds the configured size limit.",
            )

        # Resolve the explicitly declared source format.

        try:
            declared_format = SourceFormat(source_format)

        except (ValueError, TypeError):
            return source_read_failure(
                "UNSUPPORTED_SOURCE_FORMAT",
                "The declared source format is not supported.",
                ("source_format",),
            )

        # Require format-specific parsing settings.

        if declared_format == SourceFormat.CSV:

            if csv_settings is None:
                return source_read_failure(
                    "CSV_SETTINGS_REQUIRED",
                    "CSV parsing settings must be provided.",
                    ("transformations", "csv"),
                )

            if not isinstance(csv_settings, CsvParsingSettings):
                return source_read_failure(
                    "INVALID_CSV_SETTINGS",
                    "The CSV parsing settings are invalid.",
                    ("transformations", "csv"),
                )

            try:
                csv_settings = CsvParsingSettings.model_validate(
                    csv_settings.model_dump(warnings="error")
                )

            except (ValueError, TypeError):
                return source_read_failure(
                    "INVALID_CSV_SETTINGS",
                    "The CSV parsing settings are invalid.",
                    ("transformations", "csv"),
                )

        elif csv_settings is not None:
            return source_read_failure(
                "UNEXPECTED_CSV_SETTINGS",
                "CSV parsing settings are not applicable to XES.",
                ("transformations", "csv"),
            )

        # Select the registered implementation.

        reader = self._readers.get(declared_format)

        if reader is None:
            return source_read_failure(
                "SOURCE_READER_UNAVAILABLE",
                "No reader is available for the declared format.",
                ("source_format",),
            )

        result = reader.read(
            source_bytes,
            csv_settings=csv_settings,
        )

        if not isinstance(result, SourceReadResult):
            return source_read_failure(
                "INVALID_SOURCE_READER_RESULT",
                "The reader returned an invalid result.",
            )

        # Preserve diagnostics produced by the concrete reader.

        if not result.is_readable:
            return result

        # Check provenance consistency of successful results.

        if result.raw_log.source_format != declared_format:
            return source_read_failure(
                "READER_FORMAT_MISMATCH",
                "The reader returned an inconsistent source format.",
            )

        expected_hash = hashlib.sha256(
            source_bytes
        ).hexdigest()

        if result.raw_log.input_sha256.lower() != expected_hash:
            return source_read_failure(
                "READER_SOURCE_HASH_MISMATCH",
                "The reader returned inconsistent source identity.",
            )

        return result
