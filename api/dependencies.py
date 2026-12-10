"""Application service dependencies for M2 integration."""

from application.application_service_protocol import (
    ActorContext,
    AnalysisService,
)


def get_analysis_service() -> AnalysisService | None:
    """No operational service is configured by default."""
    return None


def get_trusted_context() -> ActorContext | None:
    """Trusted identity provider is not configured yet."""
    return None
