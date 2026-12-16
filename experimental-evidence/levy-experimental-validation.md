# P05 — Noncanonical and Real-World Dataset Validation

## Configuration

- Application Service: WP-M2-07.11f.
- AI explanation context: 0.1.3.
- Industrial Workspace with DFG Explorer 0.1.1.
- Previous integration commit: 02c0c39.

## Dataset source

Dafna Levy, Production Analysis with Process Mining
Technology, 2014, 4TU.ResearchData.

DOI: 10.4121/uuid:68726926-5ac5-4fab-b873-ee76ea412399

Original archive: data.zip.
Archive MD5: 46174bf470258f9895dd153c78bc8b61.

Original CSV: Production_Data.csv.

CSV SHA-256:
ef2477450926aa650e83a038cc81578a048a31ee22dfb858b5eab2a7883a21e6

The original dataset is not redistributed in this repository.

## Mapping

- Case ID: Case ID.
- Activity: Activity.
- Observation timestamp: Complete Timestamp.
- Service start: Start Timestamp.
- Resource: Resource.
- Timestamp semantics: completion.
- Case notion: production order.
- Resource role: station.
- Timestamp format: %Y/%m/%d %H:%M:%S.%f.
- Source timezone: UTC, exploratory fixed-offset assumption.

No queue-entry or explicit occurrence identifiers were mapped.

## Live analytical observations

- Cases: 225.
- Events: 4543.
- Activities: 55.
- Distinct DFG transitions: 386.
- Observed transition occurrences: 4318.
- Eligible processing intervals: 4446.
- Ambiguous candidate occurrence groups: 97.
- Processing evidence: partial.
- Queue waiting evidence: unavailable.
- L3 capacity assessment: not assessed.

Rank-1 L1 hotspot:
Round Grinding - Q.C. -> Lapping - Machine 1.

Mean observed interval: 1224370 seconds.
Support: 6 observations across 6 cases.

This is not evidence of queue waiting or capacity saturation.

## DFG presentation

Visual filtering preserves original counts and ranks.
Self-loops are available in a separate view.
The 12-transition cross-activity view contains 877
observed transition occurrences.

Filtered graphs do not constitute complete process variants.

## Automated verification

- 40 backend and AI integration tests passed.
- 24 presentation tests passed.
- Header-only synthetic variant tested with mocked AI transport.
- Levy source admission and mapping contract tested.
- Live Levy deterministic analysis inspected manually.

## Reproduction

Obtain the original archive from the cited dataset source.
Extract Production_Data.csv without modifying its content.
Set P05_LEVY_CSV to the extracted CSV path for the Levy tests.

The integrated runtime requires the WP-M2-07.11f handoff.

## Limitations

Recorded intervals are not necessarily productive machine time.
The source timezone is not independently established.
External AI explanation remains restricted to synthetic sources.
Levy external AI mapping is restricted to verified column names.
Live mapping accuracy is not established by mocked tests.
