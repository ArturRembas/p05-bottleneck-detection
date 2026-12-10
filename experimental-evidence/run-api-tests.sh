#!/usr/bin/env bash
set -e
set -o pipefail

cd "$(dirname "$0")/.."

: "${CORE_ROOT:?Set CORE_ROOT to the WP-M2-05 snapshot directory}"

CORE_ROOT="$(realpath "$CORE_ROOT")"

test -f "$CORE_ROOT/core/models/common.py"

podman run --rm -i \
  --pull=never \
  --network none \
  -v "$PWD:/workspace:ro,Z" \
  -v "$CORE_ROOT:/deterministic-core:ro,Z" \
  -w /workspace \
  localhost/p05-m2-ui-core:experimental \
  python - <<'PY'
import sys

sys.path.insert(0, "/workspace")
sys.path.insert(0, "/deterministic-core")

import core
from core.models.common import SourceFormat

assert core.__file__.startswith("/deterministic-core/")

print("Core location:", core.__file__, flush=True)

import pytest

raise SystemExit(pytest.main([
    "tests",
    "-q",
    "--import-mode=importlib",
    "-p", "no:cacheprovider",
]))
PY
