"""Deterministic normalization of lexical source values.

No identifier coercion, implicit trimming, lifecycle guessing
or mapping authorization is performed here.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from core.models.common import Lifecycle


class ValueNormalizationError(ValueError):
    """Machine-readable source value normalization failure."""

    def __init__(
        self,
        code: str,
        message: str,
    ) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class LifecycleNormalization:
    """Normalized lifecycle and its interpretation status."""

    value: Lifecycle | None

    status: Literal[
        "missing",
        "mapped",
        "unmapped",
    ]


def normalize_text(
    value: str | None,
    *,
    additional_null_markers: tuple[str, ...] | None = None,
) -> str | None:
    """Apply the declared missing-value policy.

    Significant characters, whitespace and leading zeros
    are preserved for non-missing values.
    """

    if value is None:
        return None

    if not isinstance(value, str):
        raise ValueNormalizationError(
            "INVALID_SOURCE_VALUE_TYPE",
            "Source values must be strings.",
        )

    if not value.strip():
        return None

    if (
        additional_null_markers is not None
        and value in additional_null_markers
    ):
        return None

    return value


def normalize_lifecycle(
    value: str | None,
    *,
    lifecycle_mapping: Mapping[str, Lifecycle] | None = None,
    additional_null_markers: tuple[str, ...] | None = None,
) -> LifecycleNormalization:
    """Apply an explicit source-to-canonical lifecycle mapping.

    Missing and unrecognized values remain distinguishable.
    Canonical-looking source values are not accepted implicitly.
    """

    normalized = normalize_text(
        value,
        additional_null_markers=additional_null_markers,
    )

    if normalized is None:
        return LifecycleNormalization(
            value=None,
            status="missing",
        )

    if (
        lifecycle_mapping is None
        or normalized not in lifecycle_mapping
    ):
        return LifecycleNormalization(
            value=Lifecycle.UNKNOWN,
            status="unmapped",
        )

    target = lifecycle_mapping[normalized]

    if not isinstance(target, Lifecycle):
        raise ValueNormalizationError(
            "INVALID_LIFECYCLE_TARGET",
            "The lifecycle mapping contains an invalid target.",
        )

    return LifecycleNormalization(
        value=target,
        status="mapped",
    )
