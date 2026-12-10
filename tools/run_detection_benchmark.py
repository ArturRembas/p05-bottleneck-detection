"""Run sequential independent detector benchmark workers."""
import argparse
import json
import os
import random
import subprocess
import sys
from pathlib import Path

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, required=True)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    if (len(set(args.sizes)) != len(args.sizes) or
        any(n not in (300, 3000, 12000, 30000) for n in args.sizes) or
        min(args.repetitions, args.timeout) <= 0):
        parser.error("Invalid volume matrix")
    total = len(args.sizes) * args.repetitions * 6
    done = 0
    for events in sorted(args.sizes):
        for rep in range(1, args.repetitions + 1):
            configs = [(p, f) for p in ("P1","P2","P3") for f in ("csv","xes")]
            random.Random(20261204 + events + rep).shuffle(configs)
            for profile, fmt in configs:
                label = f"{profile}/{fmt}/{events}/{rep}"
                print(f"[{done+1}/{total}] {label}", file=sys.stderr, flush=True)
                command = [sys.executable, str(Path(__file__).with_name("benchmark_detection.py")),
                           "--profile", profile, "--format", fmt, "--events", str(events),
                           "--repetition", str(rep)]
                process = subprocess.run(command, capture_output=True, text=True, timeout=args.timeout,
                                         env={**os.environ, "PYTHONHASHSEED":"0"})
                if process.stderr:
                    print(process.stderr, file=sys.stderr, end="")
                if process.returncode:
                    print(process.stdout, file=sys.stderr)
                    raise RuntimeError(f"Worker failed: {label}, exit={process.returncode}")
                result = json.loads(process.stdout)
                if (result["profile"],result["source_format"],result["event_count"],result["repetition"]) != (profile,fmt,events,rep):
                    raise ValueError(f"Incorrect worker identity: {label}")
                print(json.dumps(result, sort_keys=True, allow_nan=False), flush=True)
                done += 1
    assert done == total
    print(f"PASS: {done}/{total} workers completed.", file=sys.stderr)

if __name__ == "__main__":
    main()
