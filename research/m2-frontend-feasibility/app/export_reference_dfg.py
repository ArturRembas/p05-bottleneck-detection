"""Export an actual DFG from the WP-M2-05 reference pipeline."""

import json
import runpy
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[1]

CORE_ROOT = (
    WORKSPACE
    / "inputs/artur-snapshot/p05-m2-preparation"
    / "wp-m2-05/sandbox.zeFjm8"
)

sys.path.insert(0, str(CORE_ROOT))

reference = runpy.run_path(
    str(CORE_ROOT / "tests/integration/test_frequency_dfg.py")
)

helpers = runpy.run_path(
    str(CORE_ROOT / "tests/integration/test_ingestion_acceptance.py")
)

context = reference["prepare"](
    helpers,
    reference["REFERENCE_ROWS"],
)

result = reference["analyze"](context)

payload = json.loads(result.model_dump_json())

destination = WORKSPACE / "inputs/reference_dfg.json"

destination.write_text(
    json.dumps(payload, indent=2, ensure_ascii=False),
    encoding="utf-8",
)

print("DFG exported:", destination)
print("Top-level fields:", list(payload))
print("Result type:", type(result).__name__)
