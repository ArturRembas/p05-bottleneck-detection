"""Independent source-evidence verification for mining results.

The verifier compares analytical inventories with canonical
observations and inherited resolved occurrences.

It does not invoke mining algorithms, PM4Py discovery,
occurrence correlation or temporal reassessment.

These checks establish internal source consistency, not
source authenticity or execution authorization.
"""

from collections import Counter, defaultdict
from itertools import pairwise
from types import MappingProxyType

from core.capabilities.resource import SUPPORTED_RESOURCE_ROLES

from core.mining.context import MiningContext

from core.mining.occurrence_support import (
    affected_occurrence_anchors,
    build_occurrence_activity_support,
)
from core.mining.temporal_context import TemporalMiningContext

from core.models.capabilities import Capability

from core.models.mining import (
    AnalysisView,
    CaseSpanResult,
    FrequencyDFG,
    InterEventGapsResult,
    ObservedRepetitionsResult,
    OccurrencePerformanceResult,
    ProcessVariantsResult,
    ResourceGroupingResult,
)

class InvalidAnalyticalResultError(ValueError):
    """An analytical result does not match its prepared inputs."""


RESULT_TYPES = MappingProxyType({
    Capability.FREQUENCY_DFG: FrequencyDFG,
    Capability.PROCESS_VARIANTS: ProcessVariantsResult,
    Capability.OBSERVED_REPETITIONS: ObservedRepetitionsResult,
    Capability.INTER_EVENT_GAPS: InterEventGapsResult,
    Capability.OBSERVED_CASE_SPAN: CaseSpanResult,
    Capability.PROCESSING_DURATION: OccurrencePerformanceResult,
    Capability.QUEUE_WAITING_TIME: OccurrencePerformanceResult,
    Capability.RESOURCE_GROUPING: ResourceGroupingResult,
})


TEMPORAL_METRICS = frozenset({
    Capability.PROCESSING_DURATION,
    Capability.QUEUE_WAITING_TIME,
})


def _require(condition, message):
    """Reject inconsistent analytical evidence without raw source values."""

    if not condition:
        raise InvalidAnalyticalResultError(message)


class SourceEvidenceVerifier:
    """Prepared internal verification index.

    The canonical ordering and case population are established
    once and reused across the analytical result checks.
    """

    def __init__(
        self,
        mining: MiningContext,
        temporal: TemporalMiningContext,
    ):

        if not isinstance(mining, MiningContext):
            raise TypeError("Expected a MiningContext")

        if not isinstance(temporal, TemporalMiningContext):
            raise TypeError("Expected a TemporalMiningContext")

        if temporal.mining_context is not mining:
            raise ValueError("Verification contexts must match")

        self.mining = mining
        self.temporal = temporal

        self.events = mining.log.events

        cases = defaultdict(list)

        for event in self.events:
            cases[event.case_id].append(event)

        self.cases = MappingProxyType({
            case_id: tuple(sorted(
                events,
                key=lambda event: (
                    event.timestamp,
                    event.source_event_index,
                ),
            ))
            for case_id, events in sorted(cases.items())
        })

        self.pairs = tuple(
            (case_id, source, target)
            for case_id, events in self.cases.items()
            for source, target in pairwise(events)
        )

        self.pair_case_count = len({
            case_id
            for case_id, _, _ in self.pairs
        })

    def verify(self, capability, result):
        """Revalidate and verify one individual analytical result.

        Returns the validated result for subsequent outcome
        construction.
        """

        expected_type = RESULT_TYPES[capability]

        _require(
            type(result) is expected_type,
            "Unexpected analytical result type",
        )

        # Force validation of the serialized field values.
        # Merely validating an existing model instance may
        # not repeat all model validators.

        result = expected_type.model_validate(
            result.model_dump(mode="python")
        )

        _require(
            result.event_count == len(self.events)
            and result.case_count == len(self.cases),
            "Analytical population differs from canonical log",
        )

        view = (
            AnalysisView.RESOLVED_OCCURRENCE
            if capability in TEMPORAL_METRICS
            else AnalysisView.CANONICAL_EVENT
        )

        expected_provenance = self.mining.provenance_for(
            view=view,
            algorithm_id=capability.value.replace("_", "-"),
            algorithm_version="0.1.0",
        )

        _require(
            result.provenance == expected_provenance,
            "Analytical provenance differs from prepared context",
        )

        if capability == Capability.FREQUENCY_DFG:

            self._verify_dfg(result)
            distinct_cases = self.pair_case_count

        elif capability == Capability.PROCESS_VARIANTS:

            self._verify_variants(result)
            distinct_cases = len(self.cases)

        elif capability == Capability.OBSERVED_REPETITIONS:

            self._verify_repetitions(result)
            distinct_cases = len(self.cases)

        elif capability == Capability.INTER_EVENT_GAPS:

            self._verify_gaps(result)
            distinct_cases = self.pair_case_count

        elif capability == Capability.OBSERVED_CASE_SPAN:

            self._verify_spans(result)
            distinct_cases = len(self.cases)

        elif capability in TEMPORAL_METRICS:

            distinct_cases = self._verify_occurrences(
                capability,
                result,
            )

        else:

            distinct_cases = self._verify_resources(result)

        expected_support = self.mining.support_for(
            capability,
            distinct_case_count=distinct_cases,
        )

        _require(
            result.support == expected_support,
            "Global analytical support differs from prepared evidence",
        )

        return result

    def _verify_dfg(self, result):

        expected_activities = Counter(
            event.activity
            for event in self.events
        )

        expected_transitions = Counter(
            (source.activity, target.activity)
            for _, source, target in self.pairs
        )

        expected_starts = Counter(
            events[0].activity
            for events in self.cases.values()
        )

        expected_ends = Counter(
            events[-1].activity
            for events in self.cases.values()
        )

        _require(
            {
                item.activity: item.count
                for item in result.activities
            } == expected_activities,
            "DFG activities differ from canonical observations",
        )

        _require(
            {
                item.transition: item.count
                for item in result.transitions
            } == expected_transitions,
            "DFG transitions differ from canonical adjacency",
        )

        _require(
            {
                item.activity: item.count
                for item in result.start_activities
            } == expected_starts,
            "DFG start activities differ from canonical cases",
        )

        _require(
            {
                item.activity: item.count
                for item in result.end_activities
            } == expected_ends,
            "DFG end activities differ from canonical cases",
        )

    def _verify_variants(self, result):

        expected = {
            case_id: tuple(
                event.activity
                for event in events
            )
            for case_id, events in self.cases.items()
        }

        observed = {
            case_id: variant.activities
            for variant in result.variants
            for case_id in variant.case_ids
        }

        _require(
            observed == expected,
            "Variant sequences differ from canonical cases",
        )

    def _verify_repetitions(self, result):

        groups = defaultdict(list)

        for event in self.events:

            groups[
                (event.case_id, event.activity)
            ].append(event.source_event_index)

        expected = {
            key: tuple(sorted(indices))
            for key, indices in groups.items()
            if len(indices) > 1
        }

        observed = {
            (item.case_id, item.activity):
                item.source_event_indices

            for item in result.repetitions
        }

        _require(
            observed == expected,
            "Repetition inventory differs from canonical observations",
        )

    def _verify_gaps(self, result):

        expected = defaultdict(Counter)

        for case_id, source, target in self.pairs:

            transition = (
                source.activity,
                target.activity,
            )

            expected[transition][(
                case_id,
                source.source_event_index,
                target.source_event_index,
                source.timestamp,
                target.timestamp,
            )] += 1

        observed = {
            item.transition: Counter(
                (
                    gap.case_id,
                    gap.source_event_index,
                    gap.target_event_index,
                    gap.source_timestamp,
                    gap.target_timestamp,
                )
                for gap in item.evidence
            )
            for item in result.transitions
        }

        _require(
            observed == dict(expected),
            "Gap evidence differs from canonical adjacency",
        )

        for target in result.transitions:

            _require(
                target.support.evidence_status
                == result.support.evidence_status,
                "Gap target status differs from log-level policy",
            )

            _require(
                set(result.support.limitations).issubset(
                    target.support.limitations
                ),
                "Gap target omits log-level restrictions",
            )

    def _verify_spans(self, result):

        expected = {
            case_id: (
                len(events),
                events[0].source_event_index,
                events[-1].source_event_index,
                events[0].timestamp,
                events[-1].timestamp,
            )
            for case_id, events in self.cases.items()
        }

        observed = {
            span.case_id: (
                span.event_count,
                span.first_event_index,
                span.last_event_index,
                span.first_timestamp,
                span.last_timestamp,
            )
            for span in result.spans
        }

        _require(
            observed == expected,
            "Case-span endpoints differ from canonical cases",
        )

    def _verify_occurrences(self, capability, result):

        _require(
            result.metric == capability,
            "Occurrence metric differs from requested capability",
        )

        groups = defaultdict(list)

        for occurrence in self.temporal.occurrences:

            groups[occurrence.activity].append(
                occurrence
            )

        _require(
            result.candidate_occurrence_count
            == self.temporal.candidate_occurrence_count,
            "Candidate occurrence population differs from assessment",
        )

        targets = {
            item.activity: item
            for item in result.activities
        }

        _require(
            set(targets) == set(groups),
            "Occurrence activity inventory differs from assessment",
        )

        eligible_occurrences = (
            self.temporal.eligible_processing_occurrences
            if capability == Capability.PROCESSING_DURATION
            else self.temporal.eligible_waiting_occurrences
        )

        eligible_by_activity = defaultdict(dict)

        for occurrence in eligible_occurrences:

            eligible_by_activity[occurrence.activity][
                occurrence.source_event_indices
            ] = occurrence

        affected_anchors = affected_occurrence_anchors(
            self.temporal,
            capability,
        )

        for activity, candidates in groups.items():

            target = targets[activity]

            expected = eligible_by_activity[activity]

            observed = {
                interval.occurrence.source_event_indices:
                    interval.occurrence

                for interval in target.evidence
            }

            _require(
                observed == expected,
                "Occurrence interval evidence differs from assessment",
            )

            _require(
                target.candidate_occurrence_count == len(candidates),
                "Local candidate population differs from assessment",
            )

            expected_support = build_occurrence_activity_support(
                tuple(candidates),
                tuple(expected.values()),
                capability,
                affected_anchors,
            )

            support = target.support

            _require(
                support.coverage == expected_support.coverage
                and support.distinct_case_count
                == expected_support.distinct_case_count,
                "Local occurrence coverage differs from assessment",
            )

            _require(
                support.evidence_status == expected_support.evidence_status,
                "Local occurrence status differs from evidence policy",
            )

            _require(
                support == expected_support,
                "Local occurrence limitations differ from prepared evidence",
            )

        return len({
            occurrence.case_id
            for occurrence in eligible_occurrences
        })

    def _verify_resources(self, result):

        role = self.mining.mapping_context.resource_role

        _require(
            result.resource_role == role,
            "Resource role differs from verified mapping",
        )

        identified = tuple(
            event
            for event in self.events
            if event.resource_id is not None
        )

        _require(
            result.identified_event_count == len(identified),
            "Resource identification count differs from canonical log",
        )

        eligible = (
            identified
            if role in SUPPORTED_RESOURCE_ROLES
            else ()
        )

        groups = defaultdict(dict)

        for event in eligible:

            groups[event.resource_id][
                event.source_event_index
            ] = event.case_id

        observed = {
            resource.resource_id: {
                item.source_event_index: item.case_id
                for item in resource.observations
            }
            for resource in result.resources
        }

        _require(
            observed == dict(groups),
            "Resource inventory differs from canonical observations",
        )

        return len({
            event.case_id
            for event in eligible
        })
