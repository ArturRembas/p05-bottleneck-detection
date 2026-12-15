"""Deterministic CSV source reader for P05.

Preserves decoded lexical values and source record order.
Does not interpret missing values, timestamps or event semantics.
"""

import codecs
import csv
import hashlib
import io

from core.ingestion.source_reader import source_read_failure
from core.models.common import SourceFormat
from core.models.ingestion import (
    RawAttribute,
    RawEventLog,
    RawEventRecord,
    SourceReadResult,
)
from core.models.mapping import CsvParsingSettings
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)


DEFAULT_MAX_RECORDS = 100_000
DEFAULT_MAX_COLUMNS = 256
DEFAULT_MAX_CELLS = 1_000_000


# Candidate initial encoding support.
SUPPORTED_ENCODINGS = frozenset({
    "utf-8",
    "utf-8-sig",
    "ascii",
    "iso8859-1",
    "cp1252",
    "utf-16",
    "utf-16-le",
    "utf-16-be",
})


class CsvReader:
    """Read CSV observations using explicit parsing settings."""

    def __init__(
        self,
        *,
        max_records: int = DEFAULT_MAX_RECORDS,
        max_columns: int = DEFAULT_MAX_COLUMNS,
        max_cells: int = DEFAULT_MAX_CELLS,
    ) -> None:

        limits = {
            "max_records": max_records,
            "max_columns": max_columns,
            "max_cells": max_cells,
        }

        for name, value in limits.items():
            if type(value) is not int or value <= 0:
                raise ValueError(
                    f"{name} must be a positive integer"
                )

        self._max_records = max_records
        self._max_columns = max_columns
        self._max_cells = max_cells

    def read(
        self,
        source_bytes: bytes,
        *,
        csv_settings: CsvParsingSettings | None = None,
    ) -> SourceReadResult:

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

        if csv_settings is None:
            return source_read_failure(
                "CSV_SETTINGS_REQUIRED",
                "CSV parsing settings must be provided.",
            )

        if not isinstance(csv_settings, CsvParsingSettings):
            return source_read_failure(
                "INVALID_CSV_SETTINGS",
                "The CSV parsing settings are invalid.",
            )

        try:
            settings = CsvParsingSettings.model_validate(
                csv_settings.model_dump(warnings="error")
            )

        except (ValueError, TypeError):
            return source_read_failure(
                "INVALID_CSV_SETTINGS",
                "The CSV parsing settings are invalid.",
            )

        # Validate supported dialect settings.

        if (
            settings.delimiter == settings.quotechar
            or settings.delimiter in "\r\n\x00"
            or settings.quotechar in "\r\n\x00"
        ):
            return source_read_failure(
                "UNSUPPORTED_CSV_DIALECT",
                "The declared CSV dialect is not supported.",
                ("transformations", "csv"),
            )

        # Resolve the explicitly declared encoding.

        try:
            encoding = codecs.lookup(
                settings.encoding
            ).name

        except (LookupError, ValueError):
            return source_read_failure(
                "UNSUPPORTED_CSV_ENCODING",
                "The declared CSV encoding is not supported.",
                ("transformations", "csv", "encoding"),
            )

        if encoding not in SUPPORTED_ENCODINGS:
            return source_read_failure(
                "UNSUPPORTED_CSV_ENCODING",
                "The declared CSV encoding is not supported.",
                ("transformations", "csv", "encoding"),
            )

        # Decode without replacement or automatic fallback.

        try:
            text = source_bytes.decode(
                encoding,
                errors="strict",
            )

        except UnicodeError:
            return source_read_failure(
                "CSV_DECODING_ERROR",
                "The source cannot be decoded using the declared encoding.",
                ("transformations", "csv", "encoding"),
            )

        if text.startswith("\ufeff"):
            return source_read_failure(
                "CSV_UNEXPECTED_BOM",
                "The declared encoding does not consume the source BOM.",
            )

        if "\x00" in text:
            return source_read_failure(
                "CSV_INVALID_NULL_CHARACTER",
                "The decoded CSV contains a null character.",
            )

        # Read logical CSV records, including quoted multiline fields.

        records: list[RawEventRecord] = []

        try:
            with io.StringIO(text, newline="") as stream:

                reader = csv.reader(
                    stream,
                    delimiter=settings.delimiter,
                    quotechar=settings.quotechar,
                    doublequote=True,
                    skipinitialspace=False,
                    strict=True,
                )

                header = next(reader, None)

                if not header:
                    return source_read_failure(
                        "CSV_HEADER_MISSING",
                        "The CSV source has no usable header.",
                        ("header",),
                    )

                if len(header) > self._max_columns:
                    return source_read_failure(
                        "CSV_COLUMN_LIMIT_EXCEEDED",
                        "The source exceeds the configured column limit.",
                        ("header",),
                    )

                if any(not name.strip() for name in header):
                    return source_read_failure(
                        "CSV_BLANK_HEADER",
                        "CSV header names must not be blank.",
                        ("header",),
                    )

                if len(header) != len(set(header)):
                    return source_read_failure(
                        "CSV_DUPLICATE_HEADER",
                        "CSV header names must be unique.",
                        ("header",),
                    )

                for index, row in enumerate(reader):

                    if index >= self._max_records:
                        return source_read_failure(
                            "CSV_RECORD_LIMIT_EXCEEDED",
                            "The source exceeds the configured record limit.",
                            ("records", index),
                        )

                    if len(row) != len(header):
                        return source_read_failure(
                            "CSV_RECORD_WIDTH_MISMATCH",
                            "The CSV record does not match the header width.",
                            ("records", index),
                        )

                    if (
                        (index + 1) * len(header)
                        > self._max_cells
                    ):
                        return source_read_failure(
                            "CSV_CELL_LIMIT_EXCEEDED",
                            "The source exceeds the configured cell limit.",
                            ("records", index),
                        )

                    attributes = tuple(
                        RawAttribute(
                            name=name,
                            value=value,
                        )
                        for name, value in zip(
                            header,
                            row,
                            strict=True,
                        )
                    )

                    records.append(
                        RawEventRecord(
                            source_event_index=index,
                            csv_attributes=attributes,
                        )
                    )

        except csv.Error:
            return source_read_failure(
                "CSV_PARSE_ERROR",
                "The CSV source contains an invalid or unsupported record.",
                ("records", len(records)),
            )

        # Build the immutable intermediate log.

        raw_log = RawEventLog(
            input_sha256=hashlib.sha256(
                source_bytes
            ).hexdigest(),
            source_format=SourceFormat.CSV,
            csv_columns=tuple(header),
            records=tuple(records),
        )

        issues = ()

        if not records:
            issues = (
                ValidationIssue(
                    code="EMPTY_SOURCE",
                    message="The CSV source contains no event records.",
                    severity="warning",
                ),
            )

        return SourceReadResult(
            raw_log=raw_log,
            diagnostics=ValidationResult(
                issues=issues
            ),
        )
