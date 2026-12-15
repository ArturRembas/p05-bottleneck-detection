"""Lossless structural projection of canonical event observations.

The projected DataFrame is a derived representation intended
for structural process discovery.

It does not replace the canonical event log, resolve activity
occurrences or establish temporal metric eligibility.
"""

from typing import Final

import pandas as pd

from core.models.event_log import CanonicalEventLog


CASE_COLUMN: Final[str] = "case:concept:name"

ACTIVITY_COLUMN: Final[str] = "concept:name"

TIMESTAMP_COLUMN: Final[str] = "time:timestamp"

SOURCE_INDEX_COLUMN: Final[str] = "source_event_index"

TIMESTAMP_DTYPE: Final[str] = "datetime64[us, UTC]"

PROJECTION_COLUMNS: Final[tuple[str, ...]] = (
    CASE_COLUMN,
    ACTIVITY_COLUMN,
    TIMESTAMP_COLUMN,
    SOURCE_INDEX_COLUMN,
)


def project_canonical_log(
    log: CanonicalEventLog,
) -> pd.DataFrame:
    """Create an independent event-level discovery projection.

    Every canonical observation is represented exactly once.

    Equal timestamps are ordered by the original source index.
    This technical tie-breaker does not establish physical or
    causal ordering.

    Timestamp semantics and analytical limitations must be
    supplied by the inherited capability assessment.

    This function assumes a validated internal canonical log.
    It does not authenticate the input or authorize discovery.
    """

    if not isinstance(log, CanonicalEventLog):

        raise TypeError(
            "Expected a validated CanonicalEventLog"
        )

    ordered_events = sorted(
        log.events,
        key=lambda event: (
            event.case_id,
            event.timestamp,
            event.source_event_index,
        ),
    )

    return pd.DataFrame({
        CASE_COLUMN: pd.Series(
            [
                event.case_id
                for event in ordered_events
            ],
            dtype=object,
        ),
        ACTIVITY_COLUMN: pd.Series(
            [
                event.activity
                for event in ordered_events
            ],
            dtype=object,
        ),
        TIMESTAMP_COLUMN: pd.Series(
            [
                event.timestamp
                for event in ordered_events
            ],
            dtype=TIMESTAMP_DTYPE,
        ),
        SOURCE_INDEX_COLUMN: pd.Series(
            [
                event.source_event_index
                for event in ordered_events
            ],
            dtype=object,
        ),
    })
