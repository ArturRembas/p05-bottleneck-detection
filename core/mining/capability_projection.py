"""Implementation-status projection for deterministic mining.

Evidence availability is preserved independently of
application implementation availability.

Projection does not authorize execution or establish
the authenticity of externally constructed reports.
"""

from core.mining.registry import IMPLEMENTED_CAPABILITIES

from core.models.capabilities import (
    CapabilityReport,
    ImplementationStatus,
)


def project_execution_capabilities(
    original: CapabilityReport,
    *,
    execution_capability_report_ref: str,
) -> CapabilityReport:
    """Create the execution capability report.

    Only the report reference and implementation statuses
    may differ from the original assessment.

    Implementation availability is derived from the
    application-owned algorithm registry.

    Existing implemented statuses cannot be silently
    downgraded when the registry does not contain a
    corresponding implementation.
    """

    if not isinstance(original, CapabilityReport):

        raise TypeError(
            "Expected a CapabilityReport"
        )

    # Revalidate the inherited report rather than relying
    # solely on the runtime type of an internal object.
    validated = CapabilityReport.model_validate(
        original.model_dump(mode="python")
    )

    payload = validated.model_dump(
        mode="python"
    )

    payload["capability_report_ref"] = (
        execution_capability_report_ref
    )

    for assessment in payload["assessments"]:

        capability = assessment["capability"]

        expected_status = (
            ImplementationStatus.IMPLEMENTED

            if capability in IMPLEMENTED_CAPABILITIES

            else ImplementationStatus.NOT_IMPLEMENTED
        )

        if (
            assessment["implementation_status"]
            == ImplementationStatus.IMPLEMENTED

            and expected_status
            == ImplementationStatus.NOT_IMPLEMENTED
        ):

            raise ValueError(
                "Implementation projection cannot downgrade "
                "a previously implemented capability"
            )

        assessment["implementation_status"] = (
            expected_status
        )

    projected = CapabilityReport.model_validate(
        payload
    )

    if (
        projected.capability_report_ref
        == validated.capability_report_ref
    ):

        raise ValueError(
            "Execution capability report requires a distinct reference"
        )

    return projected
