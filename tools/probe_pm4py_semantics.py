"""Exploratory PM4Py compatibility probes for WP-M2-05.

Observations from these probes inform adapter design.
They are not production acceptance tests.
"""

from datetime import datetime, timezone
from importlib.metadata import version

import pandas as pd
import pm4py


CASE = "case:concept:name"

ACTIVITY = "concept:name"

TIME = "time:timestamp"

INDEX = "source_event_index"


def instant(value):

    return datetime.fromisoformat(value)


def make_frame(rows, dtype=None):

    frame = pd.DataFrame(
        rows,
        columns=[CASE, ACTIVITY, TIME, INDEX],
    )

    if dtype is None:

        frame[TIME] = pd.to_datetime(
            frame[TIME],
            utc=True,
        )

    else:

        frame[TIME] = pd.Series(
            frame[TIME].tolist(),
            dtype=dtype,
        )

    frame = frame.sort_values(
        [CASE, TIME, INDEX]
    ).reset_index(drop=True)

    return frame


def inspect_discovery(frame):

    dfg, starts, ends = pm4py.discover_dfg(frame)

    variants = pm4py.get_variants(frame)

    result = {
        "dfg": dict(dfg),
        "starts": dict(starts),
        "ends": dict(ends),
        "variants": dict(variants),
    }

    print(result)

    return result


def compare_result(result, expected):

    print(
        "Independent oracle agreement:",
        result == expected,
    )


def inspect_projection(frame, expected):

    print("Input dtype:", frame[TIME].dtype)

    print(
        frame[[CASE, ACTIVITY, TIME, INDEX]]
        .to_string(index=False)
    )

    print("Direct DataFrame discovery:")

    try:

        result = inspect_discovery(
            frame.copy(deep=True)
        )

        compare_result(result, expected)

    except Exception as exc:

        print(
            "DIRECT DISCOVERY FAILURE:",
            type(exc).__name__,
            str(exc),
        )

    print("Formatted DataFrame discovery:")

    try:

        formatted = pm4py.format_dataframe(
            frame.copy(deep=True)
        )

        print("Formatted dtype:", formatted[TIME].dtype)

        print(
            formatted[
                [CASE, ACTIVITY, TIME, INDEX]
            ].to_string(index=False)
        )

        result = inspect_discovery(formatted)

        compare_result(result, expected)

    except Exception as exc:

        print(
            "FORMATTED DISCOVERY FAILURE:",
            type(exc).__name__,
            str(exc),
        )


print("=== PM4PY SEMANTIC COMPATIBILITY PROBES ===")

print("Pandas:", version("pandas"))

print("PM4Py:", version("pm4py"))


# ---------------------------------------------------------
# MP-01: Equal timestamps and canonical source ordering.
# ---------------------------------------------------------

print()
print("=== MP-01: EQUAL TIMESTAMPS ===")

t0 = instant("2026-10-01T08:00:00+00:00")

t1 = instant("2026-10-01T09:00:00+00:00")

rows = [
    ("0007", "Z", t0, 0),
    ("0007", "A", t0, 1),
    ("0007", "M", t1, 2),
    ("0008", "B", t0, 3),
    ("0008", "A", t0, 4),
]

expected = {
    "dfg": {
        ("Z", "A"): 1,
        ("A", "M"): 1,
        ("B", "A"): 1,
    },
    "starts": {
        "Z": 1,
        "B": 1,
    },
    "ends": {
        "M": 1,
        "A": 1,
    },
    "variants": {
        ("Z", "A", "M"): 1,
        ("B", "A"): 1,
    },
}

for seed in (1, 2, 3):

    shuffled = pd.DataFrame(
        rows
    ).sample(
        frac=1,
        random_state=seed,
    ).values.tolist()

    frame = make_frame(shuffled)

    print()
    print("Shuffle seed:", seed)

    inspect_projection(frame, expected)


# ---------------------------------------------------------
# MP-02: Singleton cases.
# ---------------------------------------------------------

print()
print("=== MP-02: SINGLETON CASES ===")

frame = make_frame([
    ("0007", "Cutting", t0, 0),
    ("0008", "Welding", t1, 1),
])

expected = {
    "dfg": {},
    "starts": {
        "Cutting": 1,
        "Welding": 1,
    },
    "ends": {
        "Cutting": 1,
        "Welding": 1,
    },
    "variants": {
        ("Cutting",): 1,
        ("Welding",): 1,
    },
}

inspect_projection(frame, expected)


# ---------------------------------------------------------
# MP-03: Microsecond precision.
# ---------------------------------------------------------

print()
print("=== MP-03: MICROSECOND PRECISION ===")

rows = [
    (
        "P001",
        "A",
        instant("2026-10-01T08:00:00.000001+00:00"),
        0,
    ),
    (
        "P001",
        "B",
        instant("2026-10-01T08:00:00.000004+00:00"),
        1,
    ),
]

frame = make_frame(rows)

expected = {
    "dfg": {
        ("A", "B"): 1,
    },
    "starts": {"A": 1},
    "ends": {"B": 1},
    "variants": {
        ("A", "B"): 1,
    },
}

inspect_projection(frame, expected)

print("Independent gap in seconds: 0.000003")

try:

    formatted = pm4py.format_dataframe(
        frame.copy(deep=True)
    )

    performance, _, _ = (
        pm4py.discover_performance_dfg(
            formatted
        )
    )

    print("PM4Py performance output:", performance)

except Exception as exc:

    print(
        "PERFORMANCE FAILURE:",
        type(exc).__name__,
        str(exc),
    )


# ---------------------------------------------------------
# MP-04: Canonical timestamp range and DataFrame units.
# ---------------------------------------------------------

print()
print("=== MP-04: WIDE TIMESTAMP RANGE ===")

expected = {
    "dfg": {
        ("A", "B"): 1,
    },
    "starts": {"A": 1},
    "ends": {"B": 1},
    "variants": {
        ("A", "B"): 1,
    },
}

for year in (1, 1600, 2026, 2500, 9999):

    first = datetime(
        year, 1, 1, 8, 0,
        tzinfo=timezone.utc,
    )

    second = datetime(
        year, 1, 1, 8, 1,
        tzinfo=timezone.utc,
    )

    rows = [
        ("P001", "A", first, 0),
        ("P001", "B", second, 1),
    ]

    for dtype in (
        None,
        "datetime64[us, UTC]",
        "datetime64[ns, UTC]",
    ):

        print()
        print("Year:", year)
        print("Requested dtype:", dtype)

        try:

            frame = make_frame(
                rows,
                dtype=dtype,
            )

        except Exception as exc:

            print(
                "PROJECTION FAILURE:",
                type(exc).__name__,
                str(exc),
            )

            continue

        inspect_projection(frame, expected)


print()
print("=== PM4PY SEMANTIC PROBES COMPLETED ===")
