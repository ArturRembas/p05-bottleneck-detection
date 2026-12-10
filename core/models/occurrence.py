"""Domain models for observed activity occurrence evidence.

The models preserve endpoint provenance without performing
implicit correlation or inventing temporal information.
"""

from datetime import datetime
from enum import StrEnum
from typing import Self

from pydantic import ConfigDict, model_validator

from core.models.common import (
    DomainModel,
    NonBlankString,
    NonNegativeInteger,
    UtcTimestamp,
)


class EndpointField(StrEnum):

    TIMESTAMP = "timestamp"

    START_TIMESTAMP = "start_timestamp"

    QUEUE_ENTRY = "queue_entry"


class EndpointStatus(StrEnum):

    RESOLVED = "resolved"

    MISSING = "missing"

    AMBIGUOUS = "ambiguous"


class IntervalEvidenceStatus(StrEnum):

    ELIGIBLE = "eligible"

    MISSING = "missing"

    AMBIGUOUS = "ambiguous"

    CONTRADICTORY = "contradictory"


class EndpointObservation(DomainModel):
    """Reference to an observed canonical temporal value."""

    model_config = ConfigDict(frozen=True)

    source_event_index: NonNegativeInteger

    field: EndpointField

    timestamp: UtcTimestamp

    @property
    def reference(self) -> tuple[int, EndpointField]:

        return (
            self.source_event_index,
            self.field,
        )


class EndpointEvidence(DomainModel):
    """Evidence supporting one temporal endpoint.

    Concordant observations may support the same endpoint.
    Ambiguous observations are preserved without selecting
    an arbitrary timestamp.
    """

    model_config = ConfigDict(frozen=True)

    status: EndpointStatus

    observations: tuple[EndpointObservation, ...] = ()

    @property
    def instant(self) -> datetime | None:

        if self.status != EndpointStatus.RESOLVED:

            return None

        return self.observations[0].timestamp

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:

        references = [
            item.reference
            for item in self.observations
        ]

        if len(references) != len(set(references)):

            raise ValueError(
                "Duplicate endpoint observation references"
            )

        if self.status == EndpointStatus.MISSING:

            if self.observations:

                raise ValueError(
                    "Missing endpoint cannot contain observations"
                )

        elif self.status == EndpointStatus.RESOLVED:

            if not self.observations:

                raise ValueError(
                    "Resolved endpoint requires observed evidence"
                )

            if len({
                item.timestamp
                for item in self.observations
            }) != 1:

                raise ValueError(
                    "Resolved endpoint observations must agree"
                )

        elif len(self.observations) < 2:

            raise ValueError(
                "Ambiguous endpoint requires competing observations"
            )

        return self


class OccurrenceEvidence(DomainModel):
    """Evidence associated with a candidate activity occurrence.

    Construction of this model does not itself establish that
    correlation is semantically valid.

    The correlation component must establish or explicitly
    qualify the association of the referenced observations.
    """

    model_config = ConfigDict(frozen=True)

    case_id: NonBlankString

    activity: NonBlankString

    activity_instance_id: NonBlankString | None = None

    source_event_indices: tuple[NonNegativeInteger, ...]

    queue_entry: EndpointEvidence

    start: EndpointEvidence

    completion: EndpointEvidence

    association_ambiguities: tuple[NonBlankString, ...] = ()

    def _interval_status(
        self,
        earlier: EndpointEvidence,
        later: EndpointEvidence,
    ) -> IntervalEvidenceStatus:

        if (
            self.association_ambiguities
            or earlier.status == EndpointStatus.AMBIGUOUS
            or later.status == EndpointStatus.AMBIGUOUS
        ):

            return IntervalEvidenceStatus.AMBIGUOUS

        first = earlier.instant

        second = later.instant

        if first is None or second is None:

            return IntervalEvidenceStatus.MISSING

        if second < first:

            return IntervalEvidenceStatus.CONTRADICTORY

        return IntervalEvidenceStatus.ELIGIBLE

    @property
    def processing_status(self) -> IntervalEvidenceStatus:

        return self._interval_status(
            self.start,
            self.completion,
        )

    @property
    def waiting_status(self) -> IntervalEvidenceStatus:

        return self._interval_status(
            self.queue_entry,
            self.start,
        )

    @model_validator(mode="after")
    def validate_occurrence(self) -> Self:

        indices = self.source_event_indices

        if not indices:

            raise ValueError(
                "Occurrence evidence requires source observations"
            )

        if tuple(sorted(set(indices))) != indices:

            raise ValueError(
                "Source indices must be unique and ordered"
            )

        allowed_fields = (
            (
                self.queue_entry,
                {
                    EndpointField.TIMESTAMP,
                    EndpointField.QUEUE_ENTRY,
                },
            ),
            (
                self.start,
                {
                    EndpointField.TIMESTAMP,
                    EndpointField.START_TIMESTAMP,
                },
            ),
            (
                self.completion,
                {EndpointField.TIMESTAMP},
            ),
        )

        source_indices = set(indices)

        used_references = set()

        for evidence, fields in allowed_fields:

            for observation in evidence.observations:

                if (
                    observation.source_event_index
                    not in source_indices
                ):

                    raise ValueError(
                        "Endpoint reference is outside the occurrence"
                    )

                if observation.field not in fields:

                    raise ValueError(
                        "Canonical field is incompatible "
                        "with the endpoint"
                    )

                if observation.reference in used_references:

                    raise ValueError(
                        "An observed value cannot support "
                        "multiple endpoint roles"
                    )

                used_references.add(observation.reference)

        return self
