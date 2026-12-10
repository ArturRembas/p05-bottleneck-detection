"""Generate deterministic DFG artifacts for UI robustness tests."""

import json
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CORE = (
    ROOT
    / "inputs/artur-snapshot/p05-m2-preparation"
    / "wp-m2-05/sandbox.zeFjm8"
)

sys.path.insert(0, str(CORE))

reference = runpy.run_path(
    str(CORE / "tests/integration/test_frequency_dfg.py")
)

helpers = runpy.run_path(
    str(CORE / "tests/integration/test_ingestion_acceptance.py")
)

T0 = reference["T0"]
T1 = reference["T1"]
T2 = reference["T2"]

datasets = {
    "linear": [
        ("1", "A", T0),
        ("1", "B", T1),
        ("1", "C", T2),
    ],
    "self_loop": [
        ("1", "A", T0),
        ("1", "A", T1),
        ("1", "B", T2),
    ],
    "isolated": [
        ("1", "A", T0),
        ("2", "B", T0),
        ("3", "C", T0),
    ],
    "branching": [
        ("1", "A", T0),
        ("1", "B", T1),
        ("2", "A", T0),
        ("2", "C", T1),
    ],
}

expected_edges = {
    "linear": {("A", "B"): 1, ("B", "C"): 1},
    "self_loop": {("A", "A"): 1, ("A", "B"): 1},
    "isolated": {},
    "branching": {("A", "B"): 1, ("A", "C"): 1},
}

destination = ROOT / "inputs/dfg_cases"
destination.mkdir(exist_ok=True)

for name, rows in datasets.items():

    context = reference["prepare"](helpers, rows)
    result = reference["analyze"](context)

    payload = json.loads(result.model_dump_json())

    actual = {
        (edge["source_activity"], edge["target_activity"]):
        edge["count"]
        for edge in payload["transitions"]
    }

    assert actual == expected_edges[name], name
    assert payload["event_count"] == len(rows)
    assert payload["case_count"] == len({row[0] for row in rows})

    path = destination / f"{name}.json"

    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"PASS: {name} | transitions={actual}")

print("4/4 DFG reference cases verified.")
