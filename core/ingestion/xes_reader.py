"""Deterministic reader for the initial case-centric XES subset.

Preserves source observations, primitive attribute values,
attribute types and trace/event scopes without semantic inference.
"""

import hashlib

from xml.etree.ElementTree import Element

from core.ingestion.source_reader import (
    DEFAULT_MAX_SOURCE_BYTES,
    source_read_failure,
)
from core.ingestion.xes_xml import (
    XesXmlError,
    parse_xes_xml,
)
from core.models.common import SourceFormat
from core.models.ingestion import (
    RawAttribute,
    RawEventLog,
    RawEventRecord,
    SourceReadResult,
    XesAttributeType,
)
from core.models.mapping import CsvParsingSettings
from core.models.validation import (
    ValidationIssue,
    ValidationResult,
)


XES_NAMESPACE = "{http://www.xes-standard.org/}"

DEFAULT_MAX_EVENTS = 100_000
DEFAULT_MAX_SCOPE_ATTRIBUTES = 256
DEFAULT_MAX_ATTRIBUTE_ASSOCIATIONS = 1_000_000


PRIMITIVE_TYPES = frozenset(
    attribute_type.value
    for attribute_type in XesAttributeType
)


class XesStructureError(ValueError):
    """Machine-readable XES structure validation failure."""

    def __init__(
        self,
        code: str,
        message: str,
        location: tuple[str | int, ...] = (),
    ) -> None:

        super().__init__(message)

        self.code = code
        self.location = location


def _local_name(
    element: Element,
    namespace: str,
    location: tuple[str | int, ...],
) -> str:
    """Require a consistent namespace throughout the XES log."""

    tag = element.tag

    if namespace:

        if not tag.startswith(namespace):
            raise XesStructureError(
                "XES_NAMESPACE_MISMATCH",
                "The XES element has an unexpected namespace.",
                location,
            )

        return tag[len(namespace):]

    if tag.startswith("{"):
        raise XesStructureError(
            "XES_NAMESPACE_MISMATCH",
            "The XES element has an unexpected namespace.",
            location,
        )

    return tag


def _extract_attribute(
    element: Element,
    attribute_type: str,
    location: tuple[str | int, ...],
) -> RawAttribute:

    if len(element):
        raise XesStructureError(
            "XES_NESTED_ATTRIBUTE_UNSUPPORTED",
            "Nested XES attributes are not supported.",
            location,
        )

    if set(element.attrib) != {"key", "value"}:
        raise XesStructureError(
            "XES_INVALID_ATTRIBUTE",
            "A primitive XES attribute requires key and value.",
            location,
        )

    name = element.attrib["key"]

    if not name.strip():
        raise XesStructureError(
            "XES_BLANK_ATTRIBUTE_KEY",
            "XES attribute keys must not be blank.",
            location,
        )

    return RawAttribute(
        name=name,
        value=element.attrib["value"],
        xes_type=XesAttributeType(attribute_type),
    )


def _extract_attributes(
    elements: list[Element],
    namespace: str,
    location: tuple[str | int, ...],
    max_attributes: int,
) -> tuple[RawAttribute, ...]:

    if len(elements) > max_attributes:
        raise XesStructureError(
            "XES_SCOPE_ATTRIBUTE_LIMIT_EXCEEDED",
            "The XES scope exceeds the configured attribute limit.",
            location,
        )

    attributes: list[RawAttribute] = []
    names: set[str] = set()

    for index, element in enumerate(elements):

        attribute_location = location + (
            "attributes",
            index,
        )

        attribute_type = _local_name(
            element,
            namespace,
            attribute_location,
        )

        if attribute_type not in PRIMITIVE_TYPES:
            raise XesStructureError(
                "XES_ATTRIBUTE_TYPE_UNSUPPORTED",
                "The XES attribute type is not supported.",
                attribute_location,
            )

        attribute = _extract_attribute(
            element,
            attribute_type,
            attribute_location,
        )

        if attribute.name in names:
            raise XesStructureError(
                "XES_DUPLICATE_ATTRIBUTE",
                "Duplicate attribute key within an XES scope.",
                attribute_location,
            )

        names.add(attribute.name)

        attributes.append(attribute)

    return tuple(attributes)


class XesReader:
    """Read the supported XES trace/event structure."""

    def __init__(
        self,
        *,
        max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
        max_events: int = DEFAULT_MAX_EVENTS,
        max_scope_attributes: int = DEFAULT_MAX_SCOPE_ATTRIBUTES,
        max_attribute_associations: int = (
            DEFAULT_MAX_ATTRIBUTE_ASSOCIATIONS
        ),
    ) -> None:

        limits = {
            "max_source_bytes": max_source_bytes,
            "max_events": max_events,
            "max_scope_attributes": max_scope_attributes,
            "max_attribute_associations": (
                max_attribute_associations
            ),
        }

        for name, value in limits.items():

            if type(value) is not int or value <= 0:
                raise ValueError(
                    f"{name} must be a positive integer"
                )

        self._max_source_bytes = max_source_bytes
        self._max_events = max_events
        self._max_scope_attributes = max_scope_attributes

        self._max_attribute_associations = (
            max_attribute_associations
        )

    def read(
        self,
        source_bytes: bytes,
        *,
        csv_settings: CsvParsingSettings | None = None,
    ) -> SourceReadResult:

        if csv_settings is not None:

            return source_read_failure(
                "UNEXPECTED_CSV_SETTINGS",
                "CSV parsing settings are not applicable to XES.",
            )

        try:

            root = parse_xes_xml(
                source_bytes,
                max_source_bytes=self._max_source_bytes,
            )

            return self._extract_log(
                root,
                source_bytes,
            )

        except XesXmlError as exc:

            return source_read_failure(
                exc.code,
                str(exc),
            )

        except XesStructureError as exc:

            return source_read_failure(
                exc.code,
                str(exc),
                exc.location,
            )

    def _extract_log(
        self,
        root: Element,
        source_bytes: bytes,
    ) -> SourceReadResult:

        if root.tag == XES_NAMESPACE + "log":
            namespace = XES_NAMESPACE

        elif root.tag == "log":
            namespace = ""

        else:
            raise XesStructureError(
                "XES_INVALID_ROOT",
                "The source does not contain a supported XES log.",
                ("log",),
            )

        traces: list[Element] = []

        log_attributes: list[Element] = []

        declarations = {
            "extension": 0,
            "classifier": 0,
        }

        for index, child in enumerate(root):

            location = ("log", index)

            name = _local_name(
                child,
                namespace,
                location,
            )

            if name == "trace":

                traces.append(child)

            elif name == "global":

                raise XesStructureError(
                    "XES_GLOBAL_ATTRIBUTES_UNSUPPORTED",
                    "Global XES attributes are not supported.",
                    location,
                )

            elif name in declarations:

                if len(child):
                    raise XesStructureError(
                        "XES_INVALID_DECLARATION",
                        "Nested XES declarations are not supported.",
                        location,
                    )

                declarations[name] += 1

            elif name in PRIMITIVE_TYPES:

                log_attributes.append(child)

            else:

                raise XesStructureError(
                    "XES_UNSUPPORTED_LOG_ELEMENT",
                    "The XES log contains an unsupported element.",
                    location,
                )

        # Validate ignored log-level attributes as well.
        _extract_attributes(
            log_attributes,
            namespace,
            ("log",),
            self._max_scope_attributes,
        )

        records: list[RawEventRecord] = []

        empty_trace_count = 0

        attribute_associations = 0

        for trace_index, trace in enumerate(traces):

            trace_location = (
                "traces",
                trace_index,
            )

            if trace.attrib:
                raise XesStructureError(
                    "XES_TRACE_XML_ATTRIBUTES_UNSUPPORTED",
                    "XML attributes on trace elements are not supported.",
                    trace_location,
                )

            trace_attribute_elements: list[Element] = []

            event_elements: list[Element] = []

            for child_index, child in enumerate(trace):

                name = _local_name(
                    child,
                    namespace,
                    trace_location + (child_index,),
                )

                if name == "event":

                    event_elements.append(child)

                else:

                    trace_attribute_elements.append(child)

            trace_attributes = _extract_attributes(
                trace_attribute_elements,
                namespace,
                trace_location,
                self._max_scope_attributes,
            )

            if not event_elements:

                empty_trace_count += 1

            for event_index, event in enumerate(event_elements):

                event_location = trace_location + (
                    "events",
                    event_index,
                )

                if len(records) >= self._max_events:
                    raise XesStructureError(
                        "XES_EVENT_LIMIT_EXCEEDED",
                        "The XES log exceeds the configured event limit.",
                        event_location,
                    )

                if event.attrib:
                    raise XesStructureError(
                        "XES_EVENT_XML_ATTRIBUTES_UNSUPPORTED",
                        "XML attributes on event elements are not supported.",
                        event_location,
                    )

                event_attributes = _extract_attributes(
                    list(event),
                    namespace,
                    event_location,
                    self._max_scope_attributes,
                )

                attribute_associations += (
                    len(trace_attributes)
                    + len(event_attributes)
                )

                if (
                    attribute_associations
                    > self._max_attribute_associations
                ):
                    raise XesStructureError(
                        "XES_ATTRIBUTE_ASSOCIATION_LIMIT_EXCEEDED",
                        "The XES log exceeds the configured "
                        "attribute association limit.",
                        event_location,
                    )

                records.append(
                    RawEventRecord(
                        source_event_index=len(records),
                        source_trace_index=trace_index,
                        xes_trace_attributes=trace_attributes,
                        xes_event_attributes=event_attributes,
                    )
                )

        raw_log = RawEventLog(
            input_sha256=hashlib.sha256(
                source_bytes
            ).hexdigest(),
            source_format=SourceFormat.XES,
            records=tuple(records),
            trace_count=len(traces),
        )

        issues: list[ValidationIssue] = []

        if log_attributes:

            issues.append(
                ValidationIssue(
                    code="XES_LOG_ATTRIBUTES_IGNORED",
                    message=(
                        f"{len(log_attributes)} log-level "
                        "attributes are not used in normalization."
                    ),
                    severity="warning",
                    location=("log",),
                )
            )

        if declarations["extension"]:

            issues.append(
                ValidationIssue(
                    code="XES_EXTENSIONS_NOT_APPLIED",
                    message=(
                        "XES extension declarations are not "
                        "interpreted automatically."
                    ),
                    severity="warning",
                    location=("log",),
                )
            )

        if declarations["classifier"]:

            issues.append(
                ValidationIssue(
                    code="XES_CLASSIFIERS_NOT_APPLIED",
                    message=(
                        "XES classifier declarations are not "
                        "applied automatically."
                    ),
                    severity="warning",
                    location=("log",),
                )
            )

        if empty_trace_count:

            issues.append(
                ValidationIssue(
                    code="XES_EMPTY_TRACES",
                    message=(
                        f"{empty_trace_count} source traces "
                        "contain no event observations."
                    ),
                    severity="warning",
                    location=("traces",),
                )
            )

        if not records:

            issues.append(
                ValidationIssue(
                    code="EMPTY_SOURCE",
                    message=(
                        "The XES source contains no event records."
                    ),
                    severity="warning",
                )
            )

        return SourceReadResult(
            raw_log=raw_log,
            diagnostics=ValidationResult(
                issues=tuple(issues)
            ),
        )
