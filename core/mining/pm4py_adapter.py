"""Verified PM4Py structural discovery adapter.

PM4Py outputs are checked against independently reconstructed
canonical case sequences.

This adapter does not resolve occurrences, calculate temporal
metrics, assess authorization or modify capability reports.
"""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from numbers import Integral

import pm4py

from core.mining.projection import project_canonical_log

from core.models.event_log import CanonicalEventLog

from core.models.mining import (
    ActivityFrequency,
    ProcessVariant,
    TransitionFrequency,
)


class MiningExecutionError(RuntimeError):
    """A structural discovery operation could not be executed."""


class InvalidDiscoveryResultError(ValueError):
    """A discovery result violates the expected analytical contract."""


@dataclass(frozen=True, slots=True)
class DFGDiscovery:
    """Verified structural frequency discovery."""

    event_count: int

    case_count: int

    pair_case_count: int

    activities: tuple[ActivityFrequency, ...]

    transitions: tuple[TransitionFrequency, ...]

    start_activities: tuple[ActivityFrequency, ...]

    end_activities: tuple[ActivityFrequency, ...]


@dataclass(frozen=True, slots=True)
class VariantDiscovery:
    """Verified observed case-sequence discovery."""

    event_count: int

    case_count: int

    variants: tuple[ProcessVariant, ...]


def _canonical_case_sequences(
    log: CanonicalEventLog,
) -> dict[str, tuple[str, ...]]:
    """Construct an independent structural oracle.

    The oracle is derived directly from canonical observations,
    not from the projected DataFrame or PM4Py output.
    """

    if not isinstance(log, CanonicalEventLog):

        raise TypeError(
            "Expected a validated CanonicalEventLog"
        )

    cases = defaultdict(list)

    for event in log.events:

        cases[event.case_id].append(event)

    return {
        case_id: tuple(
            event.activity
            for event in sorted(
                events,
                key=lambda event: (
                    event.timestamp,
                    event.source_event_index,
                ),
            )
        )
        for case_id, events in sorted(cases.items())
    }


def _invoke_discovery(
    operation,
    log: CanonicalEventLog,
):
    """Execute a library operation on an independent projection."""

    try:

        frame = project_canonical_log(log)

        return operation(frame)

    except MemoryError:

        raise

    except Exception:

        # Do not expose arbitrary library exception messages
        # through the analytical result boundary.

        raise MiningExecutionError(
            "PM4Py structural discovery execution failed"
        ) from None


def _verified_counts(
    raw,
    expected: Mapping,
    *,
    component: str,
) -> dict:
    """Normalize positive integral counts and verify exact agreement."""

    if not isinstance(raw, Mapping):

        raise InvalidDiscoveryResultError(
            f"{component}: expected a frequency mapping"
        )

    normalized = {}

    for key, count in raw.items():

        if key not in expected:

            raise InvalidDiscoveryResultError(
                f"{component}: unexpected frequency key"
            )

        if (
            isinstance(count, bool)
            or not isinstance(count, Integral)
            or count <= 0
        ):

            raise InvalidDiscoveryResultError(
                f"{component}: invalid frequency count"
            )

        normalized[key] = int(count)

    if normalized != expected:

        raise InvalidDiscoveryResultError(
            f"{component}: frequencies differ from canonical oracle"
        )

    # Retain canonical identities and normalized library counts.
    # This is not a fallback: agreement has already been required.

    return {
        key: normalized[key]
        for key in expected
    }


def _activity_frequencies(
    counts: Mapping[str, int],
) -> tuple[ActivityFrequency, ...]:

    return tuple(
        ActivityFrequency(
            activity=activity,
            count=int(count),
        )
        for activity, count in sorted(counts.items())
    )


def discover_frequency_dfg(
    log: CanonicalEventLog,
) -> DFGDiscovery:
    """Discover and independently verify an event-level frequency DFG."""

    sequences = _canonical_case_sequences(log)

    expected_activities = Counter()

    expected_transitions = Counter()

    expected_starts = Counter()

    expected_ends = Counter()

    pair_case_count = 0

    for sequence in sequences.values():

        expected_activities.update(sequence)

        expected_transitions.update(
            zip(sequence, sequence[1:])
        )

        expected_starts[sequence[0]] += 1

        expected_ends[sequence[-1]] += 1

        pair_case_count += int(len(sequence) > 1)

    raw = _invoke_discovery(
        pm4py.discover_dfg,
        log,
    )

    if not isinstance(raw, tuple) or len(raw) != 3:

        raise InvalidDiscoveryResultError(
            "Frequency DFG: unexpected result structure"
        )

    raw_transitions, raw_starts, raw_ends = raw

    transitions = _verified_counts(
        raw_transitions,
        expected_transitions,
        component="DFG transitions",
    )

    starts = _verified_counts(
        raw_starts,
        expected_starts,
        component="DFG start activities",
    )

    ends = _verified_counts(
        raw_ends,
        expected_ends,
        component="DFG end activities",
    )

    return DFGDiscovery(
        event_count=len(log.events),
        case_count=len(sequences),
        pair_case_count=pair_case_count,
        activities=_activity_frequencies(
            expected_activities
        ),
        transitions=tuple(
            TransitionFrequency(
                source_activity=source,
                target_activity=target,
                count=count,
            )
            for (source, target), count
            in sorted(transitions.items())
        ),
        start_activities=_activity_frequencies(starts),
        end_activities=_activity_frequencies(ends),
    )


def discover_process_variants(
    log: CanonicalEventLog,
) -> VariantDiscovery:
    """Discover variants and verify exact canonical sequence counts."""

    sequences = _canonical_case_sequences(log)

    cases_by_variant = defaultdict(list)

    for case_id, sequence in sequences.items():

        cases_by_variant[sequence].append(case_id)

    expected = {
        sequence: len(case_ids)
        for sequence, case_ids in cases_by_variant.items()
    }

    raw = _invoke_discovery(
        pm4py.get_variants,
        log,
    )

    verified = _verified_counts(
        raw,
        expected,
        component="Process variants",
    )

    variants = tuple(
        ProcessVariant(
            activities=sequence,
            case_ids=tuple(
                sorted(cases_by_variant[sequence])
            ),
        )
        for sequence in sorted(verified)
    )

    return VariantDiscovery(
        event_count=len(log.events),
        case_count=len(sequences),
        variants=variants,
    )
