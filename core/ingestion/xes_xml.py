"""Controlled XML parsing for the initial P05 XES subset.

DTD declarations, external entities and processing
instructions are prohibited. No XES semantics are inferred.
"""

from xml.etree.ElementTree import Element, TreeBuilder
from xml.parsers import expat

from core.ingestion.source_reader import (
    DEFAULT_MAX_SOURCE_BYTES,
)


DEFAULT_MAX_XML_DEPTH = 16
DEFAULT_MAX_XML_ELEMENTS = 300_000
DEFAULT_MAX_XML_ATTRIBUTES = 32


class XesXmlError(ValueError):
    """Machine-readable XML parsing failure."""

    def __init__(
        self,
        code: str,
        message: str,
    ) -> None:
        super().__init__(message)
        self.code = code


def _expanded_name(name: str) -> str:
    """Convert Expat namespace names to ElementTree notation."""

    if "}" in name:
        return "{" + name

    return name


def parse_xes_xml(
    source_bytes: bytes,
    *,
    max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
    max_depth: int = DEFAULT_MAX_XML_DEPTH,
    max_elements: int = DEFAULT_MAX_XML_ELEMENTS,
    max_attributes: int = DEFAULT_MAX_XML_ATTRIBUTES,
) -> Element:
    """Parse bounded XML without loading external resources.

    Attribute values retain their XML-decoded lexical form.
    Non-whitespace element text is outside the initial subset.
    """

    limits = {
        "max_source_bytes": max_source_bytes,
        "max_depth": max_depth,
        "max_elements": max_elements,
        "max_attributes": max_attributes,
    }

    for name, value in limits.items():

        if type(value) is not int or value <= 0:
            raise ValueError(
                f"{name} must be a positive integer"
            )

    if not isinstance(source_bytes, bytes):

        raise XesXmlError(
            "INVALID_SOURCE_BYTES",
            "The source must be an immutable byte sequence.",
        )

    if not source_bytes:

        raise XesXmlError(
            "EMPTY_SOURCE_BYTES",
            "The source contains no bytes.",
        )

    if len(source_bytes) > max_source_bytes:

        raise XesXmlError(
            "SOURCE_SIZE_LIMIT_EXCEEDED",
            "The source exceeds the configured size limit.",
        )

    builder = TreeBuilder()

    depth = 0
    element_count = 0

    def start_element(
        name: str,
        attributes: dict[str, str],
    ) -> None:

        nonlocal depth, element_count

        depth += 1
        element_count += 1

        if depth > max_depth:

            raise XesXmlError(
                "XML_DEPTH_LIMIT_EXCEEDED",
                "The XML nesting depth exceeds the configured limit.",
            )

        if element_count > max_elements:

            raise XesXmlError(
                "XML_ELEMENT_LIMIT_EXCEEDED",
                "The XML document exceeds the configured element limit.",
            )

        if len(attributes) > max_attributes:

            raise XesXmlError(
                "XML_ATTRIBUTE_LIMIT_EXCEEDED",
                "An XML element exceeds the configured attribute limit.",
            )

        builder.start(
            _expanded_name(name),
            {
                _expanded_name(key): value
                for key, value in attributes.items()
            },
        )

    def end_element(name: str) -> None:

        nonlocal depth

        builder.end(
            _expanded_name(name)
        )

        depth -= 1

    def character_data(data: str) -> None:

        # Ordinary XML indentation is permitted.
        # XES source values are represented by attributes.

        if data.strip(" \t\r\n"):

            raise XesXmlError(
                "XML_TEXT_CONTENT_UNSUPPORTED",
                "Non-whitespace XML element text is not supported.",
            )

    def reject_doctype(*args) -> None:

        raise XesXmlError(
            "XML_DTD_FORBIDDEN",
            "XML document type declarations are not permitted.",
        )

    def reject_entity(*args) -> None:

        raise XesXmlError(
            "XML_ENTITY_FORBIDDEN",
            "XML entity declarations and external entities "
            "are not permitted.",
        )

    def reject_processing_instruction(*args) -> None:

        raise XesXmlError(
            "XML_PROCESSING_INSTRUCTION_FORBIDDEN",
            "XML processing instructions are not permitted.",
        )

    parser = expat.ParserCreate(
        namespace_separator="}"
    )

    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.CharacterDataHandler = character_data

    parser.StartDoctypeDeclHandler = reject_doctype
    parser.EntityDeclHandler = reject_entity
    parser.ExternalEntityRefHandler = reject_entity

    parser.ProcessingInstructionHandler = (
        reject_processing_instruction
    )

    parser.SetParamEntityParsing(
        expat.XML_PARAM_ENTITY_PARSING_NEVER
    )

    try:

        parser.Parse(
            source_bytes,
            True,
        )

    except XesXmlError:
        raise

    except expat.ExpatError as exc:

        raise XesXmlError(
            "XML_PARSE_ERROR",
            "The source does not contain well-formed "
            "supported XML.",
        ) from exc

    except (LookupError, UnicodeError, ValueError) as exc:

        raise XesXmlError(
            "XML_ENCODING_UNSUPPORTED",
            "The declared XML encoding is invalid or unsupported.",
        ) from exc

    return builder.close()
