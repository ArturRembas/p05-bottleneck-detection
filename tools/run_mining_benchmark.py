"""Execute isolated mining benchmark workers sequentially."""

import argparse
import json
import random
import subprocess
import sys

from pathlib import Path


TOOLS = Path(__file__).resolve().parent

PROFILES = ("P1", "P2", "P3")
FORMATS = ("csv", "xes")


def main():

    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument(
        "--worker",
        choices=(
            "benchmark_mining.py",
            "benchmark_mining_instrumented.py",
        ),
        default="benchmark_mining.py",
    )

    parser.add_argument(
        "--sizes",
        nargs="+",
        type=int,
        required=True,
    )

    parser.add_argument(
        "--repetitions",
        type=int,
        default=5,
    )

    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
    )

    args = parser.parse_args()

    if any(n <= 0 or n % 30 for n in args.sizes):
        parser.error("Sizes must be positive multiples of 30")

    if len(set(args.sizes)) != len(args.sizes):
        parser.error("Sizes must be unique")

    if args.repetitions <= 0 or args.timeout <= 0:
        parser.error("Repetitions and timeout must be positive")

    total = (
        len(args.sizes)
        * len(PROFILES)
        * len(FORMATS)
        * args.repetitions
    )

    completed = 0

    for events in sorted(args.sizes):

        for repetition in range(1, args.repetitions + 1):

            configurations = [
                (profile, source_format)
                for profile in PROFILES
                for source_format in FORMATS
            ]

            # Deterministic execution-order randomization
            # within each size and repetition.

            random.Random(
                20261204 + events + repetition
            ).shuffle(configurations)

            for profile, source_format in configurations:

                label = (
                    f"{profile}/{source_format}/"
                    f"{events}/{repetition}"
                )

                print(
                    f"[{completed + 1}/{total}] {label}",
                    file=sys.stderr,
                    flush=True,
                )

                command = [
                    sys.executable,
                    str(TOOLS / args.worker),
                    "--profile", profile,
                    "--format", source_format,
                    "--events", str(events),
                    "--repetition", str(repetition),
                ]

                try:

                    process = subprocess.run(
                        command,
                        capture_output=True,
                        text=True,
                        timeout=args.timeout,
                    )

                except subprocess.TimeoutExpired:

                    print(
                        f"TIMEOUT: {label}",
                        file=sys.stderr,
                        flush=True,
                    )

                    raise SystemExit(1)

                if process.stderr:

                    print(
                        process.stderr,
                        file=sys.stderr,
                    )

                if process.returncode != 0:

                    print(
                        f"FAILED: {label}; "
                        f"exit={process.returncode}",
                        file=sys.stderr,
                    )

                    print(
                        process.stdout,
                        file=sys.stderr,
                    )

                    raise SystemExit(1)

                result = json.loads(process.stdout)

                assert result["profile"] == profile
                assert result["source_format"] == source_format
                assert result["event_count"] == events
                assert result["repetition"] == repetition

                result["experiment_mode"] = (
                    "instrumented"
                    if args.worker.endswith("_instrumented.py")
                    else "uninstrumented"
                )

                print(
                    json.dumps(
                        result,
                        sort_keys=True,
                        allow_nan=False,
                    ),
                    flush=True,
                )

                completed += 1

    assert completed == total

    print(
        f"PASS: {completed}/{total} workers completed.",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
