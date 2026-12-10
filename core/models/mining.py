"""Internal domain models for deterministic process mining.

These models describe analytical results and their evidence.
They are not public API contracts or authorization tokens.
"""

from collections import Counter
from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from math import isclose, sqrt
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from core.models.capabilities import (
    Capability,
    EvidenceCoverage,
    EvidenceStatus,
    EvidenceUnit,
)

from core.models.common import (
    DomainModel,
    NonBlankString,
    NonNegativeInteger,
    PositiveInteger,
    SHA256Hex,
    UtcTimestamp,
)

from core.models.occurrence import (
    IntervalEvidenceStatus,
    OccurrenceEvidence,
)

from core.models.quality import QualityProvenance


class AnalysisView(StrEnum):
    """Declared analytical representation of the canonical log."""

    CANONICAL_EVENT = "canonical_event"

    RESOLVED_OCCURRENCE = "resolved_occurrence"


DurationSeconds = Annotated[
    float,
    Field(
        strict=True,
        ge=0,
        allow_inf_nan=False,
    ),
]


class MiningProvenance(DomainModel):
    """Traceability information for one analytical result.

    Fingerprints identify source artifacts but do not
    independently authenticate the analytical result.

    The trusted application service is responsible for
    constructing consistent provenance.
    """

    model_config = ConfigDict(frozen=True)

    quality_provenance: QualityProvenance

    capability_report_ref: NonBlankString

    canonical_log_fingerprint_version: Literal[
        "p05:canonical-log:v1"
    ] = "p05:canonical-log:v1"

    canonical_log_sha256: SHA256Hex

    mapping_fingerprint_version: Literal[
        "p05:mapping-revision:v1"
    ] = "p05:mapping-revision:v1"

    mapping_revision_fingerprint: SHA256Hex

    view: AnalysisView

    algorithm_id: NonBlankString

    algorithm_version: NonBlankString


class MetricSupport(DomainModel):
    """Evidence support for one analytical target.

    The distinct case count refers only to cases contributing
    eligible observations to the relevant metric.

    Quantitative coverage and qualitative evidence limitations
    remain separate.

    No detector ranking threshold is imposed here.
    """

    model_config = ConfigDict(frozen=True)

    coverage: EvidenceCoverage

    distinct_case_count: NonNegativeInteger

    evidence_status: EvidenceStatus

    limitations: tuple[NonBlankString, ...] = ()

    @property
    def eligible_count(self) -> int:

        return self.coverage.eligible_count

    @property
    def denominator(self) -> int | None:

        return self.coverage.denominator

    @property
    def coverage_ratio(self) -> float | None:

        return self.coverage.coverage_ratio

    @model_validator(mode="after")
    def validate_support(self) -> Self:

        eligible = self.coverage.eligible_count

        denominator = self.coverage.denominator

        cases = self.distinct_case_count

        status = self.evidence_status

        if self.coverage.unit == EvidenceUnit.RESOURCE:

            raise ValueError(
                "Resource-count evidence is outside "
                "the initial metric support scope"
            )

        if cases > eligible:

            raise ValueError(
                "Distinct case count exceeds eligible evidence"
            )

        if eligible > 0 and cases == 0:

            raise ValueError(
                "Eligible evidence requires contributing cases"
            )

        if (
            self.coverage.unit == EvidenceUnit.CASE
            and cases != eligible
        ):

            raise ValueError(
                "Case-level evidence requires one eligible "
                "observation per contributing case"
            )

        if (
            status != EvidenceStatus.AVAILABLE
            and not self.limitations
        ):

            raise ValueError(
                "Restricted evidence requires explicit limitations"
            )

        if status == EvidenceStatus.AVAILABLE:

            if (
                eligible == 0
                or denominator is None
                or eligible != denominator
            ):

                raise ValueError(
                    "Available metric evidence requires "
                    "complete nonempty known coverage"
                )

        elif status == EvidenceStatus.PARTIAL:

            if eligible == 0:

                raise ValueError(
                    "Partial metric evidence requires "
                    "eligible observations"
                )

        elif eligible != 0:

            raise ValueError(
                "Unavailable metric evidence cannot "
                "contain eligible observations"
            )

        return self


# =========================================================
# STRUCTURAL PROCESS MINING RESULTS
# =========================================================


class ActivityFrequency(DomainModel):
    """Positive frequency associated with an activity label.

    The containing result determines whether this represents
    observations, case starts or case ends.
    """

    model_config = ConfigDict(frozen=True)

    activity: NonBlankString

    count: PositiveInteger


class TransitionFrequency(DomainModel):
    """Frequency of one observed directly-follows relation."""

    model_config = ConfigDict(frozen=True)

    source_activity: NonBlankString

    target_activity: NonBlankString

    count: PositiveInteger

    @property
    def transition(self) -> tuple[str, str]:

        return (
            self.source_activity,
            self.target_activity,
        )


def _validate_structural_scope(
    provenance: MiningProvenance,
    support: MetricSupport,
    *,
    unit: EvidenceUnit,
    population: int,
    case_count: int,
) -> None:
    """Validate full-population canonical event-level results.

    Partial evidence may still cover the complete technical
    population when interpretation is qualitatively restricted.
    """

    if provenance.view != AnalysisView.CANONICAL_EVENT:

        raise ValueError(
            "Structural results require the canonical event view"
        )

    if support.coverage.unit != unit:

        raise ValueError(
            "Incompatible structural evidence unit"
        )

    if (
        support.eligible_count != population
        or support.denominator != population
    ):

        raise ValueError(
            "Structural support must describe the full population"
        )

    if support.distinct_case_count > case_count:

        raise ValueError(
            "Contributing cases exceed the structural case count"
        )


def _activity_counts(
    entries: tuple[ActivityFrequency, ...],
) -> dict[str, int]:

    counts = {
        item.activity: item.count
        for item in entries
    }

    if len(counts) != len(entries):

        raise ValueError(
            "Duplicate activity frequency entries"
        )

    return counts


class FrequencyDFG(DomainModel):
    """Observed frequency graph in the canonical event view.

    Empty edge populations are valid when all cases contain
    exactly one observation. Pair support is distinct from
    the existence of the graph itself.

    This graph does not establish causal dependencies.
    """

    model_config = ConfigDict(frozen=True)

    provenance: MiningProvenance

    support: MetricSupport

    event_count: PositiveInteger

    case_count: PositiveInteger

    activities: tuple[ActivityFrequency, ...]

    transitions: tuple[TransitionFrequency, ...]

    start_activities: tuple[ActivityFrequency, ...]

    end_activities: tuple[ActivityFrequency, ...]

    @property
    def adjacent_pair_count(self) -> int:

        return self.event_count - self.case_count

    @model_validator(mode="after")
    def validate_graph(self) -> Self:

        if self.case_count > self.event_count:

            raise ValueError(
                "Case count exceeds event count"
            )

        _validate_structural_scope(
            self.provenance,
            self.support,
            unit=EvidenceUnit.ADJACENT_PAIR,
            population=self.adjacent_pair_count,
            case_count=self.case_count,
        )

        nodes = _activity_counts(self.activities)

        starts = _activity_counts(self.start_activities)

        ends = _activity_counts(self.end_activities)

        if sum(nodes.values()) != self.event_count:

            raise ValueError(
                "Activity frequencies do not conserve events"
            )

        if sum(starts.values()) != self.case_count:

            raise ValueError(
                "Start frequencies do not conserve cases"
            )

        if sum(ends.values()) != self.case_count:

            raise ValueError(
                "End frequencies do not conserve cases"
            )

        if not (
            set(starts) <= set(nodes)
            and set(ends) <= set(nodes)
        ):

            raise ValueError(
                "Unknown start or end activity"
            )

        edge_keys = set()

        incoming: Counter[str] = Counter()

        outgoing: Counter[str] = Counter()

        for edge in self.transitions:

            if edge.transition in edge_keys:

                raise ValueError(
                    "Duplicate transition frequency"
                )

            edge_keys.add(edge.transition)

            if (
                edge.source_activity not in nodes
                or edge.target_activity not in nodes
            ):

                raise ValueError(
                    "Transition references an unknown activity"
                )

            outgoing[edge.source_activity] += edge.count

            incoming[edge.target_activity] += edge.count

        if sum(outgoing.values()) != self.adjacent_pair_count:

            raise ValueError(
                "Transition frequencies do not conserve adjacent pairs"
            )

        for activity, count in nodes.items():

            if (
                incoming[activity]
                + starts.get(activity, 0)
                != count
            ):

                raise ValueError(
                    "Incoming activity frequency is unbalanced"
                )

            if (
                outgoing[activity]
                + ends.get(activity, 0)
                != count
            ):

                raise ValueError(
                    "Outgoing activity frequency is unbalanced"
                )

        return self


class ProcessVariant(DomainModel):
    """An observed activity sequence and its contributing cases."""

    model_config = ConfigDict(frozen=True)

    activities: tuple[NonBlankString, ...]

    case_ids: tuple[NonBlankString, ...]

    @property
    def case_count(self) -> int:

        return len(self.case_ids)

    @model_validator(mode="after")
    def validate_variant(self) -> Self:

        if not self.activities:

            raise ValueError(
                "A process variant requires a nonempty sequence"
            )

        if not self.case_ids:

            raise ValueError(
                "A process variant requires contributing cases"
            )

        if len(set(self.case_ids)) != len(self.case_ids):

            raise ValueError(
                "Duplicate case identity within a variant"
            )

        return self


class ProcessVariantsResult(DomainModel):
    """Complete inventory of observed canonical case sequences."""

    model_config = ConfigDict(frozen=True)

    provenance: MiningProvenance

    support: MetricSupport

    event_count: PositiveInteger

    case_count: PositiveInteger

    variants: tuple[ProcessVariant, ...]

    @model_validator(mode="after")
    def validate_variants(self) -> Self:

        _validate_structural_scope(
            self.provenance,
            self.support,
            unit=EvidenceUnit.CASE,
            population=self.case_count,
            case_count=self.case_count,
        )

        sequences = set()

        represented_cases = set()

        represented_events = 0

        for variant in self.variants:

            if variant.activities in sequences:

                raise ValueError(
                    "Duplicate process variant sequence"
                )

            sequences.add(variant.activities)

            if represented_cases.intersection(variant.case_ids):

                raise ValueError(
                    "A case cannot belong to multiple variants"
                )

            represented_cases.update(variant.case_ids)

            represented_events += (
                len(variant.activities)
                * variant.case_count
            )

        if len(represented_cases) != self.case_count:

            raise ValueError(
                "Variants do not conserve cases"
            )

        if represented_events != self.event_count:

            raise ValueError(
                "Variants do not conserve events"
            )

        return self


class ObservedRepetition(DomainModel):
    """Repeated observation labels within one canonical case.

    These observations do not automatically represent
    distinct activity occurrences or defective rework.
    """

    model_config = ConfigDict(frozen=True)

    case_id: NonBlankString

    activity: NonBlankString

    source_event_indices: tuple[NonNegativeInteger, ...]

    @property
    def observation_count(self) -> int:

        return len(self.source_event_indices)

    @property
    def repetition_count(self) -> int:

        return self.observation_count - 1

    @model_validator(mode="after")
    def validate_repetition(self) -> Self:

        indices = self.source_event_indices

        if len(indices) < 2:

            raise ValueError(
                "Repeated observations require at least two records"
            )

        if tuple(sorted(set(indices))) != indices:

            raise ValueError(
                "Repetition source indices must be unique and ordered"
            )

        return self


class ObservedRepetitionsResult(DomainModel):
    """Inventory of repeated labels in the canonical event view.

    Support covers the analyzed observations, not the number
    of identified repetitions. An empty repetition inventory
    is a valid result for a nonempty canonical log.
    """

    model_config = ConfigDict(frozen=True)

    provenance: MiningProvenance

    support: MetricSupport

    event_count: PositiveInteger

    case_count: PositiveInteger

    repetitions: tuple[ObservedRepetition, ...]

    @property
    def total_repetition_count(self) -> int:

        return sum(
            item.repetition_count
            for item in self.repetitions
        )

    @model_validator(mode="after")
    def validate_repetitions(self) -> Self:

        if self.case_count > self.event_count:

            raise ValueError(
                "Case count exceeds event count"
            )

        _validate_structural_scope(
            self.provenance,
            self.support,
            unit=EvidenceUnit.EVENT,
            population=self.event_count,
            case_count=self.case_count,
        )

        if self.support.distinct_case_count != self.case_count:

            raise ValueError(
                "Repetition support must cover every case"
            )

        if self.support.evidence_status != EvidenceStatus.PARTIAL:

            raise ValueError(
                "Observation-level repetitions require "
                "explicit interpretation limitations"
            )

        keys = set()

        referenced_indices = set()

        affected_cases = set()

        for item in self.repetitions:

            key = (item.case_id, item.activity)

            if key in keys:

                raise ValueError(
                    "Duplicate repetition target"
                )

            keys.add(key)

            affected_cases.add(item.case_id)

            if referenced_indices.intersection(
                item.source_event_indices
            ):

                raise ValueError(
                    "Source observation reused across repetition targets"
                )

            referenced_indices.update(
                item.source_event_indices
            )

        if len(affected_cases) > self.case_count:

            raise ValueError(
                "Repeated-label cases exceed total cases"
            )

        # Every case without repeated labels requires at least
        # one observation not represented by repetition entries.
        minimum_events = (
            len(referenced_indices)
            + self.case_count
            - len(affected_cases)
        )

        if minimum_events > self.event_count:

            raise ValueError(
                "Repetition evidence exceeds the event population"
            )

        return self


# =========================================================
# TEMPORAL STATISTICS AND ELEMENTARY EVIDENCE
# =========================================================


def elapsed_microseconds(
    start: datetime,
    end: datetime,
) -> int:
    """Calculate an exact nonnegative elapsed duration.

    Endpoints must already belong to the canonical UTC domain.
    No floating-point arithmetic is used.
    """

    delta = end - start

    if delta.days < 0:

        raise ValueError(
            "Elapsed duration cannot be negative"
        )

    return (
        (delta.days * 86400 + delta.seconds)
        * 1_000_000
        + delta.microseconds
    )


class DurationStatistics(DomainModel):
    """Descriptive statistics of a nonempty interval population.

    Durations are expressed in seconds.
    Standard deviation uses the sample definition, with n - 1
    as the denominator, and is undefined for a singleton.

    Empty populations must be represented by absent statistics
    and explicit unavailable metric support.
    """

    model_config = ConfigDict(frozen=True)

    count: PositiveInteger

    sum_seconds: DurationSeconds

    mean_seconds: DurationSeconds

    median_seconds: DurationSeconds

    min_seconds: DurationSeconds

    max_seconds: DurationSeconds

    sample_std_seconds: DurationSeconds | None

    positive_count: NonNegativeInteger

    zero_count: NonNegativeInteger

    @property
    def positive_fraction(self) -> float:

        return self.positive_count / self.count

    @model_validator(mode="after")
    def validate_statistics(self) -> Self:

        if self.positive_count + self.zero_count != self.count:

            raise ValueError(
                "Positive and zero counts must conserve samples"
            )

        if not (
            self.min_seconds
            <= self.median_seconds
            <= self.max_seconds
        ):

            raise ValueError(
                "Median must lie within the observed range"
            )

        if not (
            self.min_seconds
            <= self.mean_seconds
            <= self.max_seconds
        ):

            raise ValueError(
                "Mean must lie within the observed range"
            )

        if not isclose(
            self.mean_seconds,
            self.sum_seconds / self.count,
            rel_tol=1e-12,
            abs_tol=0.0,
        ):

            raise ValueError(
                "Mean is inconsistent with sum and count"
            )

        if (
            (self.zero_count > 0)
            != (self.min_seconds == 0)
        ):

            raise ValueError(
                "Minimum is inconsistent with zero count"
            )

        if (
            (self.positive_count > 0)
            != (self.max_seconds > 0)
        ):

            raise ValueError(
                "Maximum is inconsistent with positive count"
            )

        if (
            (self.positive_count > 0)
            != (self.sum_seconds > 0)
        ):

            raise ValueError(
                "Sum is inconsistent with positive count"
            )

        if self.count == 1:

            if self.sample_std_seconds is not None:

                raise ValueError(
                    "Singleton sample deviation is undefined"
                )

            if not (
                self.min_seconds
                == self.max_seconds
                == self.mean_seconds
                == self.median_seconds
                == self.sum_seconds
            ):

                raise ValueError(
                    "Singleton statistics must describe "
                    "one observed value"
                )

        elif self.sample_std_seconds is None:

            raise ValueError(
                "Multiple samples require sample deviation"
            )

        if (
            self.positive_count == 0
            and self.sample_std_seconds not in (None, 0.0)
        ):

            raise ValueError(
                "All-zero samples require zero deviation"
            )

        return self


def _validate_endpoint_order(
    first_timestamp: datetime,
    last_timestamp: datetime,
    first_index: int,
    last_index: int,
) -> None:
    """Validate the canonical order of two distinct observations."""

    if first_index == last_index:

        raise ValueError(
            "Distinct observations require distinct source indices"
        )

    if (
        last_timestamp,
        last_index,
    ) <= (
        first_timestamp,
        first_index,
    ):

        raise ValueError(
            "Observations violate canonical temporal ordering"
        )


class AdjacentGapEvidence(DomainModel):
    """Observed gap in a declared canonical event-level sequence.

    Construction verifies local endpoint consistency, not actual
    adjacency in the complete source log. The mining algorithm
    must establish adjacency and case membership.
    """

    model_config = ConfigDict(frozen=True)

    case_id: NonBlankString

    source_activity: NonBlankString

    target_activity: NonBlankString

    source_event_index: NonNegativeInteger

    target_event_index: NonNegativeInteger

    source_timestamp: UtcTimestamp

    target_timestamp: UtcTimestamp

    @property
    def transition(self) -> tuple[str, str]:

        return (
            self.source_activity,
            self.target_activity,
        )

    @property
    def duration_microseconds(self) -> int:

        return elapsed_microseconds(
            self.source_timestamp,
            self.target_timestamp,
        )

    @property
    def duration_seconds(self) -> float:

        return self.duration_microseconds / 1_000_000

    @model_validator(mode="after")
    def validate_gap(self) -> Self:

        _validate_endpoint_order(
            self.source_timestamp,
            self.target_timestamp,
            self.source_event_index,
            self.target_event_index,
        )

        return self


class OccurrenceIntervalEvidence(DomainModel):
    """One independently eligible occurrence interval.

    Occurrence association and endpoint resolution are inherited
    from WP-M2-04. This model does not correlate observations.
    """

    model_config = ConfigDict(frozen=True)

    metric: Literal[
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ]

    occurrence: OccurrenceEvidence

    @property
    def duration_microseconds(self) -> int:

        if self.metric == Capability.PROCESSING_DURATION:

            first = self.occurrence.start.instant

            last = self.occurrence.completion.instant

        else:

            first = self.occurrence.queue_entry.instant

            last = self.occurrence.start.instant

        assert first is not None

        assert last is not None

        return elapsed_microseconds(first, last)

    @property
    def duration_seconds(self) -> float:

        return self.duration_microseconds / 1_000_000

    @model_validator(mode="after")
    def validate_interval(self) -> Self:

        status = (
            self.occurrence.processing_status
            if self.metric == Capability.PROCESSING_DURATION
            else self.occurrence.waiting_status
        )

        if status != IntervalEvidenceStatus.ELIGIBLE:

            raise ValueError(
                "Occurrence interval requires eligible evidence"
            )

        return self


class CaseSpan(DomainModel):
    """Elapsed window between observed case boundaries.

    A singleton case has zero observed span.
    Observed span is not necessarily complete process lead time.
    """

    model_config = ConfigDict(frozen=True)

    case_id: NonBlankString

    event_count: PositiveInteger

    first_event_index: NonNegativeInteger

    last_event_index: NonNegativeInteger

    first_timestamp: UtcTimestamp

    last_timestamp: UtcTimestamp

    @property
    def duration_microseconds(self) -> int:

        return elapsed_microseconds(
            self.first_timestamp,
            self.last_timestamp,
        )

    @property
    def duration_seconds(self) -> float:

        return self.duration_microseconds / 1_000_000

    @model_validator(mode="after")
    def validate_span(self) -> Self:

        if self.event_count == 1:

            if (
                self.first_event_index != self.last_event_index
                or self.first_timestamp != self.last_timestamp
            ):

                raise ValueError(
                    "Singleton case requires identical boundaries"
                )

        else:

            _validate_endpoint_order(
                self.first_timestamp,
                self.last_timestamp,
                self.first_event_index,
                self.last_event_index,
            )

        return self


# =========================================================
# TEMPORAL PERFORMANCE AGGREGATES
# =========================================================


MAX_ELAPSED_MICROSECONDS = (
    3_652_059 * 86_400_000_000 - 1
)


def duration_statistics_from_microseconds(
    samples: Iterable[int],
) -> DurationStatistics | None:
    """Calculate descriptive statistics from exact durations.

    Integer arithmetic is used for elementary durations,
    sums, squared sums and the sample variance numerator.

    Conversion to floating-point seconds occurs only at
    the statistics representation boundary.
    """

    values = tuple(samples)

    if not values:
        return None

    for value in values:
        if (
            type(value) is not int
            or not 0 <= value <= MAX_ELAPSED_MICROSECONDS
        ):
            raise ValueError(
                "Invalid canonical duration in microseconds"
            )

    ordered = sorted(values)

    count = len(ordered)

    total = sum(ordered)

    positive_count = sum(
        value > 0 for value in ordered
    )

    middle = count // 2

    if count % 2:
        median_seconds = ordered[middle] / 1_000_000
    else:
        median_seconds = (
            ordered[middle - 1] + ordered[middle]
        ) / 2_000_000

    sample_std_seconds = None

    if count > 1:
        squared_sum = sum(
            value * value for value in ordered
        )

        variance_numerator = (
            count * squared_sum - total * total
        )

        sample_std_seconds = sqrt(
            variance_numerator / (count * (count - 1))
        ) / 1_000_000

    return DurationStatistics(
        count=count,
        sum_seconds=total / 1_000_000,
        mean_seconds=total / (count * 1_000_000),
        median_seconds=median_seconds,
        min_seconds=ordered[0] / 1_000_000,
        max_seconds=ordered[-1] / 1_000_000,
        sample_std_seconds=sample_std_seconds,
        positive_count=positive_count,
        zero_count=count - positive_count,
    )


def _validate_temporal_population(
    support: MetricSupport,
    *,
    unit: EvidenceUnit,
    eligible_count: int,
    case_ids: set[str],
) -> None:

    if support.coverage.unit != unit:
        raise ValueError(
            "Incompatible temporal evidence unit"
        )

    if support.eligible_count != eligible_count:
        raise ValueError(
            "Support does not match eligible evidence"
        )

    if support.distinct_case_count != len(case_ids):
        raise ValueError(
            "Support does not match contributing cases"
        )


def _validate_duration_statistics(
    statistics: DurationStatistics | None,
    durations: Iterable[int],
) -> None:

    expected = duration_statistics_from_microseconds(
        durations
    )

    if statistics != expected:
        raise ValueError(
            "Statistics do not match exact interval evidence"
        )


def _validate_aggregate_scope(
    provenance: MiningProvenance,
    support: MetricSupport,
    *,
    view: AnalysisView,
    unit: EvidenceUnit,
    event_count: int,
    case_count: int,
) -> None:

    if provenance.view != view:
        raise ValueError(
            "Incompatible temporal analysis view"
        )

    if support.coverage.unit != unit:
        raise ValueError(
            "Incompatible temporal evidence unit"
        )

    if case_count > event_count:
        raise ValueError(
            "Case count exceeds event count"
        )

    if support.distinct_case_count > case_count:
        raise ValueError(
            "Contributing cases exceed total cases"
        )


def _validate_aggregate_status(
    support: MetricSupport,
    target_supports: Iterable[MetricSupport],
) -> None:
    """Prevent global availability from hiding restricted targets."""

    if (
        support.evidence_status == EvidenceStatus.AVAILABLE
        and any(
            item.evidence_status != EvidenceStatus.AVAILABLE
            for item in target_supports
        )
    ):
        raise ValueError(
            "Available aggregate cannot hide restricted targets"
        )


class TransitionPerformance(DomainModel):
    """Observed inter-event gap distribution for one relation."""

    model_config = ConfigDict(frozen=True)

    source_activity: NonBlankString

    target_activity: NonBlankString

    support: MetricSupport

    statistics: DurationStatistics

    evidence: tuple[AdjacentGapEvidence, ...]

    @property
    def transition(self) -> tuple[str, str]:
        return self.source_activity, self.target_activity

    @model_validator(mode="after")
    def validate_performance(self) -> Self:

        if not self.evidence:
            raise ValueError(
                "Transition performance requires observed gaps"
            )

        keys = set()

        for gap in self.evidence:

            if gap.transition != self.transition:
                raise ValueError(
                    "Gap does not match transition target"
                )

            key = (
                gap.source_event_index,
                gap.target_event_index,
            )

            if key in keys:
                raise ValueError(
                    "Duplicate adjacent gap evidence"
                )

            keys.add(key)

        _validate_temporal_population(
            self.support,
            unit=EvidenceUnit.ADJACENT_PAIR,
            eligible_count=len(self.evidence),
            case_ids={
                gap.case_id for gap in self.evidence
            },
        )

        if self.support.denominator != len(self.evidence):
            raise ValueError(
                "Transition support must cover all observed gaps"
            )

        _validate_duration_statistics(
            self.statistics,
            (
                gap.duration_microseconds
                for gap in self.evidence
            ),
        )

        return self


class ActivityPerformance(DomainModel):
    """Occurrence-level processing or waiting distribution.

    Candidate group counts are not assumed to be established
    occurrence population sizes.
    """

    model_config = ConfigDict(frozen=True)

    activity: NonBlankString

    metric: Literal[
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ]

    candidate_occurrence_count: PositiveInteger

    support: MetricSupport

    statistics: DurationStatistics | None

    evidence: tuple[OccurrenceIntervalEvidence, ...]

    @model_validator(mode="after")
    def validate_performance(self) -> Self:

        indices = set()

        for interval in self.evidence:

            if interval.metric != self.metric:
                raise ValueError(
                    "Occurrence evidence metric mismatch"
                )

            if interval.occurrence.activity != self.activity:
                raise ValueError(
                    "Occurrence evidence activity mismatch"
                )

            members = interval.occurrence.source_event_indices

            if indices.intersection(members):
                raise ValueError(
                    "Source observation reused across intervals"
                )

            indices.update(members)

        _validate_temporal_population(
            self.support,
            unit=EvidenceUnit.OCCURRENCE,
            eligible_count=len(self.evidence),
            case_ids={
                item.occurrence.case_id
                for item in self.evidence
            },
        )

        if (
            self.support.eligible_count
            > self.candidate_occurrence_count
        ):
            raise ValueError(
                "Eligible intervals exceed candidate groups"
            )

        if self.support.denominator not in (
            None,
            self.candidate_occurrence_count,
        ):
            raise ValueError(
                "Known denominator must match candidate groups"
            )

        _validate_duration_statistics(
            self.statistics,
            (
                item.duration_microseconds
                for item in self.evidence
            ),
        )

        return self


class InterEventGapsResult(DomainModel):
    """Complete inventory of gaps in the canonical event view."""

    model_config = ConfigDict(frozen=True)

    provenance: MiningProvenance

    support: MetricSupport

    event_count: PositiveInteger

    case_count: PositiveInteger

    transitions: tuple[TransitionPerformance, ...]

    @model_validator(mode="after")
    def validate_result(self) -> Self:

        _validate_aggregate_scope(
            self.provenance,
            self.support,
            view=AnalysisView.CANONICAL_EVENT,
            unit=EvidenceUnit.ADJACENT_PAIR,
            event_count=self.event_count,
            case_count=self.case_count,
        )

        targets = set()

        cases = set()

        sources = set()

        destinations = set()

        references = {}

        for item in self.transitions:

            if item.transition in targets:
                raise ValueError(
                    "Duplicate transition performance target"
                )

            targets.add(item.transition)

            for gap in item.evidence:

                if (
                    gap.source_event_index in sources
                    or gap.target_event_index in destinations
                ):
                    raise ValueError(
                        "Adjacent gap sequence contains branching"
                    )

                sources.add(gap.source_event_index)

                destinations.add(gap.target_event_index)

                cases.add(gap.case_id)

                for index, activity, timestamp in (
                    (
                        gap.source_event_index,
                        gap.source_activity,
                        gap.source_timestamp,
                    ),
                    (
                        gap.target_event_index,
                        gap.target_activity,
                        gap.target_timestamp,
                    ),
                ):

                    identity = (
                        gap.case_id,
                        activity,
                        timestamp,
                    )

                    if (
                        index in references
                        and references[index] != identity
                    ):
                        raise ValueError(
                            "Inconsistent source observation reference"
                        )

                    references[index] = identity

        _validate_temporal_population(
            self.support,
            unit=EvidenceUnit.ADJACENT_PAIR,
            eligible_count=len(sources),
            case_ids=cases,
        )

        expected_pairs = (
            self.event_count - self.case_count
        )

        if (
            self.support.eligible_count != expected_pairs
            or self.support.denominator != expected_pairs
        ):
            raise ValueError(
                "Gap inventory does not conserve adjacent pairs"
            )

        if len(references) != len(sources) + len(cases):
            raise ValueError(
                "Gap evidence does not form one sequence per case"
            )

        _validate_aggregate_status(
            self.support,
            (item.support for item in self.transitions),
        )

        return self


class OccurrencePerformanceResult(DomainModel):
    """Complete activity inventory for one occurrence metric."""

    model_config = ConfigDict(frozen=True)

    provenance: MiningProvenance

    metric: Literal[
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ]

    support: MetricSupport

    event_count: PositiveInteger

    case_count: PositiveInteger

    candidate_occurrence_count: PositiveInteger

    activities: tuple[ActivityPerformance, ...]

    @model_validator(mode="after")
    def validate_result(self) -> Self:

        _validate_aggregate_scope(
            self.provenance,
            self.support,
            view=AnalysisView.RESOLVED_OCCURRENCE,
            unit=EvidenceUnit.OCCURRENCE,
            event_count=self.event_count,
            case_count=self.case_count,
        )

        if not (
            self.case_count
            <= self.candidate_occurrence_count
            <= self.event_count
        ):
            raise ValueError(
                "Invalid candidate occurrence population"
            )

        targets = set()

        cases = set()

        indices = set()

        candidate_count = 0

        eligible_count = 0

        unknown_denominator = False

        for item in self.activities:

            if item.activity in targets:
                raise ValueError(
                    "Duplicate activity performance target"
                )

            targets.add(item.activity)

            if item.metric != self.metric:
                raise ValueError(
                    "Activity performance metric mismatch"
                )

            candidate_count += (
                item.candidate_occurrence_count
            )

            eligible_count += item.support.eligible_count

            if item.support.denominator is None:
                unknown_denominator = True

            for interval in item.evidence:

                occurrence = interval.occurrence

                if indices.intersection(
                    occurrence.source_event_indices
                ):
                    raise ValueError(
                        "Source observation reused across activities"
                    )

                indices.update(
                    occurrence.source_event_indices
                )

                cases.add(occurrence.case_id)

        if candidate_count != self.candidate_occurrence_count:
            raise ValueError(
                "Activity inventory does not conserve candidate groups"
            )

        _validate_temporal_population(
            self.support,
            unit=EvidenceUnit.OCCURRENCE,
            eligible_count=eligible_count,
            case_ids=cases,
        )

        expected_denominator = (
            None
            if unknown_denominator
            else candidate_count
        )

        if self.support.denominator != expected_denominator:
            raise ValueError(
                "Aggregate occurrence denominator is inconsistent"
            )

        minimum_events = (
            len(indices)
            + candidate_count
            - eligible_count
        )

        if minimum_events > self.event_count:
            raise ValueError(
                "Occurrence evidence exceeds the event population"
            )

        _validate_aggregate_status(
            self.support,
            (item.support for item in self.activities),
        )

        return self


class CaseSpanResult(DomainModel):
    """Observed spans of all canonical cases.

    Singleton cases contribute genuine zero-duration samples.
    """

    model_config = ConfigDict(frozen=True)

    provenance: MiningProvenance

    support: MetricSupport

    event_count: PositiveInteger

    case_count: PositiveInteger

    statistics: DurationStatistics

    spans: tuple[CaseSpan, ...]

    @model_validator(mode="after")
    def validate_result(self) -> Self:

        _validate_aggregate_scope(
            self.provenance,
            self.support,
            view=AnalysisView.CANONICAL_EVENT,
            unit=EvidenceUnit.CASE,
            event_count=self.event_count,
            case_count=self.case_count,
        )

        cases = set()

        indices = set()

        for span in self.spans:

            if span.case_id in cases:
                raise ValueError(
                    "Duplicate case span"
                )

            cases.add(span.case_id)

            boundaries = {
                span.first_event_index,
                span.last_event_index,
            }

            if indices.intersection(boundaries):
                raise ValueError(
                    "Source observation reused across case spans"
                )

            indices.update(boundaries)

        _validate_temporal_population(
            self.support,
            unit=EvidenceUnit.CASE,
            eligible_count=len(self.spans),
            case_ids=cases,
        )

        if (
            len(self.spans) != self.case_count
            or self.support.denominator != self.case_count
        ):
            raise ValueError(
                "Span inventory does not conserve cases"
            )

        if sum(
            span.event_count for span in self.spans
        ) != self.event_count:
            raise ValueError(
                "Span inventory does not conserve events"
            )

        _validate_duration_statistics(
            self.statistics,
            (
                span.duration_microseconds
                for span in self.spans
            ),
        )

        return self


# =========================================================
# RESOURCE GROUPING RESULTS
# =========================================================


class ResourceObservation(DomainModel):
    """Reference to one resource-attributed canonical observation.

    This reference does not establish assignment of a resource
    to an entire activity occurrence or temporal interval.
    """

    model_config = ConfigDict(frozen=True)

    case_id: NonBlankString

    source_event_index: NonNegativeInteger


class ResourceFrequency(DomainModel):
    """Canonical observations grouped by declared resource ID.

    Observation frequencies must not be interpreted as resource
    utilization, processing workload or production capacity.
    """

    model_config = ConfigDict(frozen=True)

    resource_id: NonBlankString

    observations: tuple[ResourceObservation, ...]

    @property
    def observation_count(self) -> int:

        return len(self.observations)

    @property
    def distinct_case_count(self) -> int:

        return len({
            item.case_id
            for item in self.observations
        })

    @model_validator(mode="after")
    def validate_resource_frequency(self) -> Self:

        if not self.observations:

            raise ValueError(
                "Resource grouping requires observations"
            )

        indices = tuple(
            item.source_event_index
            for item in self.observations
        )

        if tuple(sorted(set(indices))) != indices:

            raise ValueError(
                "Resource observation indices must be "
                "unique and ordered"
            )

        return self


class ResourceGroupingResult(DomainModel):
    """Event-level grouping by declared resource identity.

    Identification completeness is distinct from admissibility.

    The trusted application service must verify the declared
    resource role against the inherited capability assessment.
    This model does not duplicate the supported-role policy.

    No resource interval assignment, utilization or capacity
    assessment is implied by these results.
    """

    model_config = ConfigDict(frozen=True)

    provenance: MiningProvenance

    support: MetricSupport

    resource_role: NonBlankString | None

    event_count: PositiveInteger

    case_count: PositiveInteger

    identified_event_count: NonNegativeInteger

    resources: tuple[ResourceFrequency, ...]

    @property
    def unidentified_event_count(self) -> int:

        return (
            self.event_count
            - self.identified_event_count
        )

    @property
    def resource_count(self) -> int:

        return len(self.resources)

    @property
    def identification_ratio(self) -> float:

        return (
            self.identified_event_count
            / self.event_count
        )

    @model_validator(mode="after")
    def validate_grouping(self) -> Self:

        if self.provenance.view != AnalysisView.CANONICAL_EVENT:

            raise ValueError(
                "Resource grouping requires the canonical event view"
            )

        if self.support.coverage.unit != EvidenceUnit.EVENT:

            raise ValueError(
                "Resource grouping requires event-level evidence"
            )

        if self.case_count > self.event_count:

            raise ValueError(
                "Case count exceeds event count"
            )

        if self.identified_event_count > self.event_count:

            raise ValueError(
                "Identified observations exceed event population"
            )

        if self.support.denominator != self.event_count:

            raise ValueError(
                "Resource coverage must use the full event population"
            )

        eligible = self.support.eligible_count

        if (
            eligible > 0
            and self.resource_role is None
        ):

            raise ValueError(
                "Eligible resource observations require a declared role"
            )

        if eligible not in (
            0,
            self.identified_event_count,
        ):

            raise ValueError(
                "Resource grouping must include all admissible "
                "identified observations or explicitly abstain"
            )

        resource_ids = set()

        observation_indices = set()

        contributing_cases = set()

        for resource in self.resources:

            if resource.resource_id in resource_ids:

                raise ValueError(
                    "Duplicate resource grouping target"
                )

            resource_ids.add(resource.resource_id)

            for item in resource.observations:

                if item.source_event_index in observation_indices:

                    raise ValueError(
                        "Source observation reused across resources"
                    )

                observation_indices.add(
                    item.source_event_index
                )

                contributing_cases.add(
                    item.case_id
                )

        if len(observation_indices) != eligible:

            raise ValueError(
                "Resource inventory does not conserve "
                "eligible observations"
            )

        if (
            len(contributing_cases)
            != self.support.distinct_case_count
        ):

            raise ValueError(
                "Resource support does not match contributing cases"
            )

        if len(contributing_cases) > self.case_count:

            raise ValueError(
                "Resource contributing cases exceed total cases"
            )

        # Every noncontributing case requires at least one
        # observation outside the eligible resource population.

        minimum_events = (
            eligible
            + self.case_count
            - len(contributing_cases)
        )

        if minimum_events > self.event_count:

            raise ValueError(
                "Resource evidence exceeds the event population"
            )

        return self
