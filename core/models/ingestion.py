"""Intermediate source-reading models for P05.

Raw observations preserve source values without assigning
operational semantics or performing canonical normalization.
"""

from enum import StrEnum
from typing import Self

from pydantic import ConfigDict, StrictStr, model_validator

from core.models.common import (
    DomainModel,
    NonBlankString,
    NonNegativeInteger,
    SelectorScope,
    SHA256Hex,
    SourceFormat,
)
from core.models.mapping import FieldSelector
from core.models.validation import ValidationResult


class XesAttributeType(StrEnum):
    """Primitive XES attribute types represented by the reader."""

    STRING = "string"
    DATE = "date"
    INT = "int"
    FLOAT = "float"
    BOOLEAN = "boolean"
    ID = "id"


class RawAttribute(DomainModel):
    """One source attribute before semantic normalization."""

    model_config = ConfigDict(frozen=True)

    name: NonBlankString
    value: StrictStr

    xes_type: XesAttributeType | None = None


class RawEventRecord(DomainModel):
    """One source observation in deterministic traversal order."""

    model_config = ConfigDict(frozen=True)

    source_event_index: NonNegativeInteger

    csv_attributes: tuple[RawAttribute, ...] = ()

    xes_trace_attributes: tuple[RawAttribute, ...] = ()

    xes_event_attributes: tuple[RawAttribute, ...] = ()

    source_trace_index: NonNegativeInteger | None = None

    @model_validator(mode="after")
    def validate_attribute_scopes(self) -> Self:

        groups = (
            self.csv_attributes,
            self.xes_trace_attributes,
            self.xes_event_attributes,
        )

        for group in groups:
            names = [attribute.name for attribute in group]

            if len(names) != len(set(names)):
                raise ValueError(
                    "Duplicate attribute name within source scope"
                )

        if self.source_trace_index is None:

            if not self.csv_attributes:
                raise ValueError(
                    "CSV records require source attributes"
                )

            if self.xes_trace_attributes or self.xes_event_attributes:
                raise ValueError(
                    "XES attributes require a source trace index"
                )

            if any(
                attribute.xes_type is not None
                for attribute in self.csv_attributes
            ):
                raise ValueError(
                    "CSV attributes cannot declare an XES type"
                )

        else:

            if self.csv_attributes:
                raise ValueError(
                    "XES records cannot contain CSV attributes"
                )

            for attribute in (
                self.xes_trace_attributes
                + self.xes_event_attributes
            ):
                if attribute.xes_type is None:
                    raise ValueError(
                        "XES attributes require a declared type"
                    )

        return self

    def select(
        self,
        selector: FieldSelector,
    ) -> RawAttribute | None:
        """Resolve a selector without changing its source value."""

        groups = {
            SelectorScope.CSV_COLUMN:
                self.csv_attributes,

            SelectorScope.XES_TRACE_ATTRIBUTE:
                self.xes_trace_attributes,

            SelectorScope.XES_EVENT_ATTRIBUTE:
                self.xes_event_attributes,
        }

        for attribute in groups[selector.scope]:
            if attribute.name == selector.name:
                return attribute

        return None


class RawEventLog(DomainModel):
    """Source observations before canonical normalization."""

    model_config = ConfigDict(frozen=True)

    input_sha256: SHA256Hex
    source_format: SourceFormat

    records: tuple[RawEventRecord, ...]

    csv_columns: tuple[NonBlankString, ...] = ()

    trace_count: NonNegativeInteger | None = None

    @property
    def event_count(self) -> int:
        return len(self.records)

    @model_validator(mode="after")
    def validate_source_structure(self) -> Self:

        is_csv = self.source_format == SourceFormat.CSV

        if is_csv:

            if not self.csv_columns:
                raise ValueError(
                    "CSV logs require source column names"
                )

            if len(self.csv_columns) != len(set(self.csv_columns)):
                raise ValueError(
                    "Duplicate CSV column names"
                )

            if self.trace_count is not None:
                raise ValueError(
                    "CSV logs cannot declare a trace count"
                )

        else:

            if self.csv_columns:
                raise ValueError(
                    "XES logs cannot declare CSV columns"
                )

            if self.trace_count is None:
                raise ValueError(
                    "XES logs require a trace count"
                )

        previous_trace = None
        previous_trace_attributes = ()

        for expected_index, record in enumerate(self.records):

            if record.source_event_index != expected_index:
                raise ValueError(
                    "Source event indices must follow traversal order"
                )

            if is_csv:

                if record.source_trace_index is not None:
                    raise ValueError(
                        "CSV log contains an XES record"
                    )

                names = tuple(
                    attribute.name
                    for attribute in record.csv_attributes
                )

                if names != self.csv_columns:
                    raise ValueError(
                        "CSV record does not match declared columns"
                    )

            else:

                trace_index = record.source_trace_index

                if trace_index is None:
                    raise ValueError(
                        "XES log contains a CSV record"
                    )

                if trace_index >= self.trace_count:
                    raise ValueError(
                        "Source trace index exceeds trace count"
                    )

                if (
                    previous_trace is not None
                    and trace_index < previous_trace
                ):
                    raise ValueError(
                        "Source traces must follow traversal order"
                    )

                if trace_index == previous_trace:
                    if (
                        record.xes_trace_attributes
                        != previous_trace_attributes
                    ):
                        raise ValueError(
                            "Inconsistent attributes within source trace"
                        )

                previous_trace = trace_index

                previous_trace_attributes = (
                    record.xes_trace_attributes
                )

        return self


class SourceReadResult(DomainModel):
    """Result of source reading, not ingestion authorization."""

    model_config = ConfigDict(frozen=True)

    raw_log: RawEventLog | None = None

    diagnostics: ValidationResult

    @property
    def is_readable(self) -> bool:
        return (
            self.raw_log is not None
            and self.diagnostics.is_valid
        )

    @model_validator(mode="after")
    def validate_result_consistency(self) -> Self:

        if self.raw_log is None and self.diagnostics.is_valid:
            raise ValueError(
                "Missing raw log requires a blocking diagnostic"
            )

        if self.raw_log is not None and not self.diagnostics.is_valid:
            raise ValueError(
                "Blocking diagnostics cannot accompany a readable log"
            )

        return self
