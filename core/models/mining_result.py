"""Integrated deterministic mining result for P05.

Cross-result consistency checks are necessary but do not
authenticate the source log, mapping or execution context.

Only completed analytical results participate in numerical
and structural cross-validation.
"""

from collections import Counter, defaultdict
from datetime import datetime
from typing import Self

from pydantic import ConfigDict, model_validator

from core.models.capabilities import (
    Capability,
    CapabilityReport,
    ImplementationStatus,
)

from core.models.common import (
    DomainModel,
    PositiveInteger,
    SHA256Hex,
)

from core.models.mining_outcomes import (
    AnalysisExecutionStatus,
    AnalysisOutcome,
    AnalysisResult,
)


def _frequency_counts(entries):

    return Counter({
        item.activity: item.count
        for item in entries
    })


def _transition_counts(entries):

    return Counter({
        item.transition: item.count
        for item in entries
    })


def _case_sequences(variants):

    return {
        case_id: variant.activities
        for variant in variants.variants
        for case_id in variant.case_ids
    }


def _gaps_by_case(gaps):

    result = defaultdict(list)

    for target in gaps.transitions:
        for gap in target.evidence:
            result[gap.case_id].append(gap)

    for items in result.values():
        items.sort(
            key=lambda item: (
                item.source_timestamp,
                item.source_event_index,
            )
        )

    return dict(result)


def _validate_graph_and_variants(graph, sequences):

    nodes = Counter()

    transitions = Counter()

    starts = Counter()

    ends = Counter()

    pair_cases = 0

    for sequence in sequences.values():

        nodes.update(sequence)

        transitions.update(
            zip(sequence, sequence[1:])
        )

        starts[sequence[0]] += 1

        ends[sequence[-1]] += 1

        pair_cases += int(len(sequence) > 1)

    if (
        _frequency_counts(graph.activities) != nodes
        or _transition_counts(graph.transitions) != transitions
        or _frequency_counts(graph.start_activities) != starts
        or _frequency_counts(graph.end_activities) != ends
        or graph.support.distinct_case_count != pair_cases
    ):
        raise ValueError(
            "DFG is inconsistent with process variants"
        )


def _validate_graph_and_gaps(graph, gaps):

    frequencies = Counter({
        item.transition: item.support.eligible_count
        for item in gaps.transitions
    })

    if (
        _transition_counts(graph.transitions) != frequencies
        or graph.support.distinct_case_count
        != gaps.support.distinct_case_count
    ):
        raise ValueError(
            "DFG is inconsistent with adjacent gap frequencies"
        )


def _validate_variants_and_gaps(sequences, case_gaps):

    expected_cases = {
        case_id
        for case_id, sequence in sequences.items()
        if len(sequence) > 1
    }

    if set(case_gaps) != expected_cases:
        raise ValueError(
            "Gap case inventory differs from process variants"
        )

    for case_id, items in case_gaps.items():

        observed = (
            items[0].source_activity,
            *(item.target_activity for item in items),
        )

        if observed != sequences[case_id]:
            raise ValueError(
                "Gap sequence differs from process variant"
            )


def _validate_variants_and_repetitions(
    sequences,
    repetitions,
):

    expected = {}

    for case_id, sequence in sequences.items():

        for activity, count in Counter(sequence).items():

            if count > 1:

                expected[(case_id, activity)] = count

    observed = {
        (item.case_id, item.activity): item.observation_count
        for item in repetitions.repetitions
    }

    if observed != expected:
        raise ValueError(
            "Repetition frequencies differ from process variants"
        )


def _validate_gaps_and_repetitions(
    case_gaps,
    repetitions,
):

    expected = {}

    for case_id, items in case_gaps.items():

        members = defaultdict(list)

        members[items[0].source_activity].append(
            items[0].source_event_index
        )

        for gap in items:

            members[gap.target_activity].append(
                gap.target_event_index
            )

        for activity, indices in members.items():

            if len(indices) > 1:

                expected[(case_id, activity)] = tuple(
                    sorted(indices)
                )

    observed = {
        (item.case_id, item.activity): item.source_event_indices
        for item in repetitions.repetitions
    }

    if observed != expected:
        raise ValueError(
            "Repetition references differ from adjacent gaps"
        )


def _validate_variants_and_spans(sequences, spans):

    expected = {
        case_id: len(sequence)
        for case_id, sequence in sequences.items()
    }

    observed = {
        item.case_id: item.event_count
        for item in spans.spans
    }

    if observed != expected:
        raise ValueError(
            "Case span populations differ from process variants"
        )


def _validate_gaps_and_spans(case_gaps, spans):

    expected_cases = {
        item.case_id
        for item in spans.spans
        if item.event_count > 1
    }

    if set(case_gaps) != expected_cases:
        raise ValueError(
            "Gap case inventory differs from case spans"
        )

    for span in spans.spans:

        items = case_gaps.get(span.case_id)

        if items is None:
            continue

        first = items[0]

        last = items[-1]

        if (
            len(items) != span.event_count - 1
            or first.source_event_index != span.first_event_index
            or last.target_event_index != span.last_event_index
            or first.source_timestamp != span.first_timestamp
            or last.target_timestamp != span.last_timestamp
            or sum(
                item.duration_microseconds
                for item in items
            ) != span.duration_microseconds
        ):
            raise ValueError(
                "Case span differs from adjacent gap evidence"
            )


def _occurrence_inventory(result):

    return {
        interval.occurrence.source_event_indices: (
            interval.occurrence
        )
        for activity in result.activities
        for interval in activity.evidence
    }


def _validate_occurrence_results(processing, waiting):

    if (
        processing.candidate_occurrence_count
        != waiting.candidate_occurrence_count
        or processing.support.denominator
        != waiting.support.denominator
    ):
        raise ValueError(
            "Processing and waiting populations differ"
        )

    def activity_populations(result):

        return {
            item.activity: (
                item.candidate_occurrence_count,
                item.support.denominator,
            )
            for item in result.activities
        }

    if (
        activity_populations(processing)
        != activity_populations(waiting)
    ):
        raise ValueError(
            "Processing and waiting activity populations differ"
        )

    processing_occurrences = _occurrence_inventory(
        processing
    )

    waiting_occurrences = _occurrence_inventory(
        waiting
    )

    processing_by_index = {
        index: occurrence
        for occurrence in processing_occurrences.values()
        for index in occurrence.source_event_indices
    }

    for occurrence in waiting_occurrences.values():

        for index in occurrence.source_event_indices:

            other = processing_by_index.get(index)

            if other is not None and other != occurrence:

                raise ValueError(
                    "Processing and waiting occurrence evidence differs"
                )

    for key, occurrence in processing_occurrences.items():

        if (
            occurrence.waiting_status == "eligible"
            and key not in waiting_occurrences
        ):
            raise ValueError(
                "Eligible waiting interval omitted from result"
            )

    for key, occurrence in waiting_occurrences.items():

        if (
            occurrence.processing_status == "eligible"
            and key not in processing_occurrences
        ):
            raise ValueError(
                "Eligible processing interval omitted from result"
            )


def _validate_source_references(
    results,
    event_count,
    case_count,
):
    """Compare identities of source observations when exposed.

    A result may contain only part of an observation identity,
    for example a resource reference contains no timestamp.

    Missing identity components do not establish equivalence.
    """

    references = {}

    def register(
        index: int,
        case_id: str,
        activity: str | None = None,
        timestamp: datetime | None = None,
    ):

        identity = (case_id, activity, timestamp)

        previous = references.get(index)

        if previous is None:

            references[index] = identity

            return

        merged = []

        for old, new in zip(previous, identity):

            if (
                old is not None
                and new is not None
                and old != new
            ):
                raise ValueError(
                    "Cross-result source observation identity differs"
                )

            merged.append(
                old if old is not None else new
            )

        references[index] = tuple(merged)

    gaps = results.get(Capability.INTER_EVENT_GAPS)

    if gaps is not None:

        for target in gaps.transitions:

            for gap in target.evidence:

                register(
                    gap.source_event_index,
                    gap.case_id,
                    gap.source_activity,
                    gap.source_timestamp,
                )

                register(
                    gap.target_event_index,
                    gap.case_id,
                    gap.target_activity,
                    gap.target_timestamp,
                )

    spans = results.get(Capability.OBSERVED_CASE_SPAN)

    if spans is not None:

        for span in spans.spans:

            register(
                span.first_event_index,
                span.case_id,
                timestamp=span.first_timestamp,
            )

            register(
                span.last_event_index,
                span.case_id,
                timestamp=span.last_timestamp,
            )

    repetitions = results.get(
        Capability.OBSERVED_REPETITIONS
    )

    if repetitions is not None:

        for item in repetitions.repetitions:

            for index in item.source_event_indices:

                register(
                    index,
                    item.case_id,
                    item.activity,
                )

    resource_grouping = results.get(
        Capability.RESOURCE_GROUPING
    )

    if resource_grouping is not None:

        for resource in resource_grouping.resources:

            for item in resource.observations:

                register(
                    item.source_event_index,
                    item.case_id,
                )

    for metric in (
        Capability.PROCESSING_DURATION,
        Capability.QUEUE_WAITING_TIME,
    ):

        performance = results.get(metric)

        if performance is None:
            continue

        for target in performance.activities:

            for interval in target.evidence:

                occurrence = interval.occurrence

                for index in occurrence.source_event_indices:

                    register(
                        index,
                        occurrence.case_id,
                        occurrence.activity,
                    )

                for endpoint in (
                    occurrence.queue_entry,
                    occurrence.start,
                    occurrence.completion,
                ):

                    for observation in endpoint.observations:

                        if observation.field == "timestamp":

                            register(
                                observation.source_event_index,
                                occurrence.case_id,
                                occurrence.activity,
                                observation.timestamp,
                            )

    if len(references) > event_count:
        raise ValueError(
            "Cross-result references exceed event population"
        )

    referenced_cases = {
        identity[0]
        for identity in references.values()
    }

    if len(referenced_cases) > case_count:
        raise ValueError(
            "Cross-result references exceed case population"
        )

    if spans is not None:

        known_cases = {
            item.case_id
            for item in spans.spans
        }

        if not referenced_cases <= known_cases:
            raise ValueError(
                "Source reference identifies an unknown case"
            )

    variants = results.get(Capability.PROCESS_VARIANTS)

    if variants is not None:

        sequences = _case_sequences(variants)

        observed = Counter()

        for case_id, activity, _ in references.values():

            if case_id not in sequences:
                raise ValueError(
                    "Source reference identifies an unknown case"
                )

            if activity is not None:

                observed[(case_id, activity)] += 1

        expected = {
            (case_id, activity): count
            for case_id, sequence in sequences.items()
            for activity, count in Counter(sequence).items()
        }

        if any(
            count > expected.get(key, 0)
            for key, count in observed.items()
        ):
            raise ValueError(
                "Source references exceed variant activity population"
            )


class MiningResult(DomainModel):
    """Integrated execution result for all analytical capabilities.

    The report retains successful, failed and skipped outcomes.

    Its provenance and consistency checks do not replace the
    trusted service boundary or source-level verification.
    """

    model_config = ConfigDict(frozen=True)

    original_capability_report: CapabilityReport

    execution_capability_report: CapabilityReport

    canonical_log_sha256: SHA256Hex

    mapping_revision_fingerprint: SHA256Hex

    event_count: PositiveInteger

    case_count: PositiveInteger

    outcomes: tuple[AnalysisOutcome, ...]

    @property
    def has_failures(self) -> bool:

        return any(
            item.status == AnalysisExecutionStatus.FAILED
            for item in self.outcomes
        )

    def outcome_for(
        self,
        capability: Capability,
    ) -> AnalysisOutcome:

        for item in self.outcomes:

            if item.capability == capability:

                return item

        raise KeyError(capability)

    @model_validator(mode="after")
    def validate_integrated_result(self) -> Self:

        if self.case_count > self.event_count:

            raise ValueError(
                "Case count exceeds event count"
            )

        original = self.original_capability_report

        execution = self.execution_capability_report

        if (
            original.capability_report_ref
            == execution.capability_report_ref
        ):
            raise ValueError(
                "Execution report requires a distinct reference"
            )

        if original.provenance != execution.provenance:

            raise ValueError(
                "Capability report provenance differs"
            )

        original_assessments = {
            item.capability: item
            for item in original.assessments
        }

        execution_assessments = {
            item.capability: item
            for item in execution.assessments
        }

        for capability in Capability:

            before = original_assessments[capability]

            after = execution_assessments[capability]

            if (
                before.model_dump(
                    exclude={"implementation_status"}
                )
                != after.model_dump(
                    exclude={"implementation_status"}
                )
            ):
                raise ValueError(
                    "Implementation projection changed evidence assessment"
                )

            if (
                before.implementation_status
                == ImplementationStatus.IMPLEMENTED
                and after.implementation_status
                != ImplementationStatus.IMPLEMENTED
            ):
                raise ValueError(
                    "Implementation projection cannot downgrade capability"
                )

        seen = set()

        results: dict[Capability, AnalysisResult] = {}

        for outcome in self.outcomes:

            capability = outcome.capability

            if capability in seen:

                raise ValueError(
                    "Duplicate analytical outcome"
                )

            seen.add(capability)

            if (
                outcome.assessment
                != execution_assessments[capability]
            ):
                raise ValueError(
                    "Outcome assessment differs from execution report"
                )

            result = outcome.result

            if result is None:
                continue

            provenance = result.provenance

            if (
                provenance.quality_provenance
                != execution.provenance
                or provenance.capability_report_ref
                != execution.capability_report_ref
                or provenance.canonical_log_sha256
                != self.canonical_log_sha256
                or provenance.mapping_revision_fingerprint
                != self.mapping_revision_fingerprint
            ):
                raise ValueError(
                    "Analytical result provenance differs"
                )

            if (
                result.event_count != self.event_count
                or result.case_count != self.case_count
            ):
                raise ValueError(
                    "Analytical result population differs"
                )

            results[capability] = result

        if seen != set(Capability):

            raise ValueError(
                "Incomplete analytical outcome inventory"
            )

        self._validate_cross_results(results)

        return self

    def _validate_cross_results(self, results) -> None:

        graph = results.get(Capability.FREQUENCY_DFG)

        variants = results.get(Capability.PROCESS_VARIANTS)

        repetitions = results.get(
            Capability.OBSERVED_REPETITIONS
        )

        gaps = results.get(Capability.INTER_EVENT_GAPS)

        spans = results.get(Capability.OBSERVED_CASE_SPAN)

        processing = results.get(
            Capability.PROCESSING_DURATION
        )

        waiting = results.get(
            Capability.QUEUE_WAITING_TIME
        )

        if variants is not None:

            sequences = _case_sequences(variants)

            if graph is not None:

                _validate_graph_and_variants(
                    graph, sequences
                )

            if repetitions is not None:

                _validate_variants_and_repetitions(
                    sequences, repetitions
                )

            if spans is not None:

                _validate_variants_and_spans(
                    sequences, spans
                )

        if gaps is not None:

            case_gaps = _gaps_by_case(gaps)

            if graph is not None:

                _validate_graph_and_gaps(graph, gaps)

            if variants is not None:

                _validate_variants_and_gaps(
                    sequences, case_gaps
                )

            if repetitions is not None:

                _validate_gaps_and_repetitions(
                    case_gaps, repetitions
                )

            if spans is not None:

                _validate_gaps_and_spans(
                    case_gaps, spans
                )

        if processing is not None and waiting is not None:

            _validate_occurrence_results(
                processing, waiting
            )

        _validate_source_references(
            results,
            self.event_count,
            self.case_count,
        )
