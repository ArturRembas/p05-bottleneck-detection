"""Instrumented mining benchmark.

Instrumentation is local to the experimental worker process.
Application source files remain unchanged.
"""

import argparse
import json

from collections import Counter, defaultdict
from functools import wraps
from time import perf_counter_ns
from types import MappingProxyType

import benchmark_mining as baseline

from core.services import mining_service as service


TIMINGS = defaultdict(int)
CALLS = Counter()


def measure(name, function, *args, **kwargs):

    start = perf_counter_ns()

    try:

        return function(*args, **kwargs)

    finally:

        TIMINGS[name] += perf_counter_ns() - start

        CALLS[name] += 1


def wrap(name, function):

    @wraps(function)
    def measured(*args, **kwargs):

        return measure(
            name,
            function,
            *args,
            **kwargs,
        )

    return measured


def install_instrumentation():

    phases = {
        "assess_quality_and_capabilities":
            "quality_assessment",

        "project_execution_capabilities":
            "capability_projection",

        "prepare_mining_context":
            "mining_context",

        "prepare_temporal_mining_context":
            "temporal_context",
    }

    expected = set(phases.values())

    for attribute, phase in phases.items():

        original = getattr(service, attribute)

        setattr(
            service,
            attribute,
            wrap(phase, original),
        )

    original_verifier = service.SourceEvidenceVerifier

    class InstrumentedVerifier(original_verifier):

        def __init__(self, *args, **kwargs):

            measure(
                "verification_index",
                super().__init__,
                *args,
                **kwargs,
            )

        def verify(self, capability, result):

            return measure(
                f"verification.{capability.value}",
                super().verify,
                capability,
                result,
            )

    service.SourceEvidenceVerifier = (
        InstrumentedVerifier
    )

    expected.add("verification_index")

    for attribute in (
        "EVENT_ALGORITHMS",
        "OCCURRENCE_ALGORITHMS",
    ):

        registry = getattr(service, attribute)

        instrumented = {}

        for capability, algorithm in registry.items():

            phase = f"algorithm.{capability.value}"

            instrumented[capability] = wrap(
                phase,
                algorithm,
            )

            expected.add(phase)

            expected.add(
                f"verification.{capability.value}"
            )

        setattr(
            service,
            attribute,
            MappingProxyType(instrumented),
        )

    service.MiningResult = wrap(
        "integrated_model_validation",
        service.MiningResult,
    )

    expected.add("integrated_model_validation")

    return expected


def main():

    parser = argparse.ArgumentParser(
        description=__doc__,
    )

    parser.add_argument(
        "--profile",
        required=True,
        choices=("P1", "P2", "P3"),
    )

    parser.add_argument(
        "--format",
        dest="source_format",
        required=True,
        choices=("csv", "xes"),
    )

    parser.add_argument(
        "--events",
        type=int,
        required=True,
    )

    parser.add_argument(
        "--repetition",
        type=int,
        default=1,
    )

    args = parser.parse_args()

    assert args.events > 0
    assert args.repetition > 0

    expected = install_instrumentation()

    result = baseline.worker(
        args.profile,
        args.source_format,
        args.events,
        args.repetition,
    )

    assert set(CALLS) == expected

    assert all(
        count == 1
        for count in CALLS.values()
    )

    assert len([
        name for name in CALLS
        if name.startswith("algorithm.")
    ]) == 8

    assert len([
        name for name in CALLS
        if name.startswith("verification.")
    ]) == 8

    phases = {
        name: elapsed / 1_000_000
        for name, elapsed in TIMINGS.items()
    }

    total = result["timings_ms"]["mining_service_ms"]

    measured = sum(phases.values())

    assert measured <= total

    result["phase_timings_ms"] = phases

    result["phase_call_counts"] = dict(CALLS)

    result["phase_accounted_ms"] = measured

    result["phase_residual_ms"] = total - measured

    print(
        json.dumps(
            result,
            sort_keys=True,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
