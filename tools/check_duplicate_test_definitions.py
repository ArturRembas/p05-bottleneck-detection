"""Detect repeated module-level function definitions in test files.

Duplicate definitions may silently replace earlier tests
or helpers during Python module loading.

Exit status:
    0: no duplicate definitions detected
    1: duplicate definitions detected
    2: invalid input or source parsing failure
"""

import argparse
import ast
import sys
import tokenize

from collections import defaultdict
from pathlib import Path


def find_duplicate_definitions(path):

    with tokenize.open(path) as source:

        tree = ast.parse(
            source.read(),
            filename=str(path),
        )

    definitions = defaultdict(list)

    for node in tree.body:

        if isinstance(
            node,
            (ast.FunctionDef, ast.AsyncFunctionDef),
        ):

            definitions[node.name].append(node.lineno)

    return {
        name: tuple(lines)
        for name, lines in definitions.items()
        if len(lines) > 1
    }


def main():

    parser = argparse.ArgumentParser(
        description=__doc__,
    )

    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=Path("tests"),
        help="Python file or test directory to inspect",
    )

    args = parser.parse_args()

    if args.path.is_file():

        files = [args.path]

    elif args.path.is_dir():

        files = sorted(args.path.rglob("*.py"))

    else:

        print(
            f"ERROR: Path not found: {args.path}",
            file=sys.stderr,
        )

        return 2

    if not files:

        print(
            "ERROR: No Python files found.",
            file=sys.stderr,
        )

        return 2

    duplicate_groups = 0

    shadowed_definitions = 0

    affected_files = 0

    for path in files:

        try:

            duplicates = find_duplicate_definitions(path)

        except (OSError, SyntaxError, UnicodeError) as error:

            print(
                f"ERROR: Cannot inspect {path}: {error}",
                file=sys.stderr,
            )

            return 2

        if not duplicates:

            continue

        affected_files += 1

        for name, lines in sorted(duplicates.items()):

            duplicate_groups += 1

            shadowed_definitions += len(lines) - 1

            print(
                f"DUPLICATE: {path}: {name}: "
                f"lines={','.join(map(str, lines))}"
            )

    print()
    print("=== DUPLICATE DEFINITION GUARD ===")

    print("Python files inspected:", len(files))

    print("Affected files:", affected_files)

    print("Duplicate function groups:", duplicate_groups)

    print("Shadowed definitions:", shadowed_definitions)

    if duplicate_groups:

        print("FAIL: Duplicate function definitions detected.")

        return 1

    print("PASS: No duplicate module-level function definitions.")

    return 0


if __name__ == "__main__":

    raise SystemExit(main())
