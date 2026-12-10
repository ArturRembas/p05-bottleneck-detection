"""Mapping models for the TASK-03 v0.1.0 contract.

Structural validity does not establish trusted approval
or authorization to perform ingestion.
"""

from typing import Annotated, ClassVar, Literal, Self

from pydantic import (
    ConfigDict,
    Field,
    StrictStr,
    field_validator,
    model_validator,
)

from core.models.common import (
    ApprovalStatus,
    DomainModel,
    Lifecycle,
    NonBlankString,
    PositiveInteger,
    SelectorScope,
    SHA256Hex,
    SchemaVersion,
    SourceFormat,
    TimestampSemantics,
    UtcTimestamp,
)


class MappingModel(DomainModel):
    """Shared policy for mapping contract models."""

    model_config = ConfigDict(frozen=True)

    non_nullable_optional: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> Self:
        """Distinguish omitted fields from explicit null values."""

        for name in sorted(
            self.model_fields_set & self.non_nullable_optional
        ):
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be explicitly null")

        return self


class FieldSelector(MappingModel):
    scope: SelectorScope
    name: NonBlankString


class FieldMapping(MappingModel):
    non_nullable_optional = frozenset({
        "event_id",
        "activity_instance_id",
        "lifecycle",
        "resource_id",
        "start_timestamp",
        "queue_entry",
    })

    case_id: FieldSelector
    activity: FieldSelector
    timestamp: FieldSelector

    event_id: FieldSelector | None = None
    activity_instance_id: FieldSelector | None = None
    lifecycle: FieldSelector | None = None
    resource_id: FieldSelector | None = None
    start_timestamp: FieldSelector | None = None
    queue_entry: FieldSelector | None = None


class CsvParsingSettings(MappingModel):
    encoding: NonBlankString

    delimiter: Annotated[
        StrictStr,
        Field(min_length=1, max_length=1),
    ]

    quotechar: Annotated[
        StrictStr,
        Field(min_length=1, max_length=1),
    ]

    header: Literal[True]

    @field_validator("header", mode="before")
    @classmethod
    def validate_header(cls, value):
        if value is not True:
            raise ValueError("CSV header must be true")

        return value


class FieldTimeRule(MappingModel):
    non_nullable_optional = frozenset({"timestamp_format"})

    timestamp_format: NonBlankString | None = None
    source_timezone: NonBlankString | None = None

    @model_validator(mode="after")
    def require_declared_rule(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Field time rule cannot be empty")

        return self


class FieldTimeRules(MappingModel):
    non_nullable_optional = frozenset({
        "timestamp",
        "start_timestamp",
        "queue_entry",
    })

    timestamp: FieldTimeRule | None = None
    start_timestamp: FieldTimeRule | None = None
    queue_entry: FieldTimeRule | None = None


class MappingTransformations(MappingModel):
    non_nullable_optional = frozenset({
        "csv",
        "lifecycle_mapping",
        "resource_role",
        "timestamp_semantics_detail",
        "field_time_rules",
        "additional_null_markers",
        "correlation_rule",
    })

    timestamp_format: NonBlankString
    identifier_policy: Literal["preserve_string"]
    null_policy: Literal["empty_or_blank"]
    ordering: Literal["timestamp_then_source_event_index"]

    csv: CsvParsingSettings | None = None

    lifecycle_mapping: dict[StrictStr, Lifecycle] | None = None

    resource_role: NonBlankString | None = None

    timestamp_semantics_detail: NonBlankString | None = None

    field_time_rules: FieldTimeRules | None = None

    additional_null_markers: tuple[NonBlankString, ...] | None = None

    correlation_rule: Literal["case_activity_instance"] | None = None

    @model_validator(mode="after")
    def validate_null_markers(self) -> Self:
        markers = self.additional_null_markers

        if markers is not None:
            if len(markers) != len(set(markers)):
                raise ValueError("Additional null markers must be unique")

        return self


class MappingApproval(MappingModel):
    non_nullable_optional = frozenset({
        "mapping_id",
        "mapping_version",
        "input_sha256",
        "actor_ref",
        "confirmed_at",
        "approval_ref",
    })

    status: ApprovalStatus

    mapping_id: NonBlankString | None = None
    mapping_version: PositiveInteger | None = None
    input_sha256: SHA256Hex | None = None

    actor_ref: NonBlankString | None = None
    confirmed_at: UtcTimestamp | None = None
    approval_ref: NonBlankString | None = None

    @model_validator(mode="after")
    def require_confirmation_references(self) -> Self:
        if self.status == ApprovalStatus.CONFIRMED:
            missing = [
                name
                for name in sorted(self.non_nullable_optional)
                if getattr(self, name) is None
            ]

            if missing:
                raise ValueError(
                    "Confirmed mapping requires: "
                    + ", ".join(missing)
                )

        return self


class EventLogMapping(MappingModel):
    """Declarative source-to-canonical mapping revision."""

    schema_version: SchemaVersion
    input_sha256: SHA256Hex
    source_format: SourceFormat
    case_notion: NonBlankString

    mapping_id: NonBlankString
    mapping_version: PositiveInteger

    timestamp_semantics: TimestampSemantics
    source_timezone: NonBlankString | None = None

    field_mapping: FieldMapping
    transformations: MappingTransformations
    approval: MappingApproval

    @model_validator(mode="after")
    def validate_format_constraints(self) -> Self:
        is_csv = self.source_format == SourceFormat.CSV

        if is_csv and self.transformations.csv is None:
            raise ValueError("CSV parsing settings are required")

        if not is_csv and self.transformations.csv is not None:
            raise ValueError(
                "CSV parsing settings are not permitted for XES"
            )

        for name in type(self.field_mapping).model_fields:
            selector = getattr(self.field_mapping, name)

            if selector is None:
                continue

            if is_csv:
                expected = SelectorScope.CSV_COLUMN

            elif name == "case_id":
                expected = SelectorScope.XES_TRACE_ATTRIBUTE

            else:
                expected = SelectorScope.XES_EVENT_ATTRIBUTE

            if selector.scope != expected:
                raise ValueError(
                    f"Invalid selector scope for {name}: "
                    f"expected {expected.value}"
                )

        if self.timestamp_semantics == TimestampSemantics.OTHER_OBSERVED:
            if self.transformations.timestamp_semantics_detail is None:
                raise ValueError(
                    "other_observed requires timestamp_semantics_detail"
                )

        return self

    def to_contract_dict(self) -> dict:
        """Serialize without introducing omitted optional fields."""

        return self.model_dump(
            mode="json",
            exclude_unset=True,
        )
