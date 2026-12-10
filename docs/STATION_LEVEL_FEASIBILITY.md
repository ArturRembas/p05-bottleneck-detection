# P05 — Station-Level Feasibility (HD-09)

**Checkpoint:** WP-M2-06.8  
**Status:** Candidate technical disposition; group approval and Docker probe pending.  
**Scope:** Current activity-level detector baseline after WP-M2-06.7.

## 1. Decision proposed

Defer workstation-level L2 ranking. The current detector supports directed transition L1 and activity L2. L3 capacity assessment remains reserved/not assessed. This is a scope and evidence limitation, not a finding of zero waiting or absence of station bottlenecks. No application or public API changes are proposed here.

## 2. Source contract inspection

The archived `detection-contract-inspection.log` records these inherited contracts, whose file integrity is checked by the acceptance script against the WP-M2-05 manifest.

| Contract | What it establishes | What it does not establish |
|---|---|---|
| `OccurrenceEvidence` | Correlated candidate occurrence, endpoint evidence and source observation indices | Assignment of the entire waiting interval to a station |
| `OccurrenceIntervalEvidence` | Independently eligible processing or queue-entry/start interval | Queue location or station responsibility |
| `ActivityPerformance` | Eligible interval inventory, candidate group count, statistics and support per activity | Complete individual ineligible occurrence inventory partitioned by station |
| `ResourceObservation` / `ResourceFrequency` | Event index and case ID grouped by recorded resource ID | Assignment of a complete interval or utilization |
| `ResourceGroupingResult` | Resource role, event-level observations, identified counts and event coverage | Occurrence-level station denominator or capacity |
| `DetectionTarget` | Transition or activity | Workstation target |

A join by source event index can associate observed resource labels with recorded events. Even a confirmed `station` role does not, by itself, specify whether a queue-entry label denotes a destination, a shared buffer or the physical waiting location, nor which station is responsible for the complete interval. Machine, operator and pool identifiers cannot be treated as station identifiers without a confirmed mapping.

## 3. Identifiability counterexamples

These are independent hypothetical semantic counterexamples, not historical plant experiments.

**Attribution:** queue entry and service start are observed at 0 and 30 seconds; the service-start record has station S1. The same observations are compatible with waiting at S1 or waiting in a shared buffer before dispatch to S1. A waiting duration of 30 seconds is identifiable; station-local waiting is not. Even identical labels on all recorded events do not prove interval ownership without a confirmed semantics/routing rule.

**Denominator:** suppose an activity has six established occurrences, three eligible waits independently attributed to S1, and three ineligible waits with unknown station attribution. If all three excluded occurrences belong to S1, its coverage is 3/6. If all belong to S2, its coverage is 3/3. Both scenarios preserve the activity population and eligible waits. Neither station denominator is established by the eligible inventory alone. This is not a claim that every possible complete raw log has identical resource records: additional confirmed assignment data can resolve the ambiguity.

**Capacity:** even an attributable, fully covered waiting interval does not establish insufficient station capacity. Queue dynamics, resource availability and workload/capacity semantics would require separate evidence and validation.

## 4. Prerequisites for reopening station-level implementation

1. Confirm station identity and resource-role semantics, including queue destination versus queue location.
2. Define an occurrence-to-station attribution rule (including handoffs, shared queues, conflicting and missing labels) validated against data and domain experts.
3. Preserve a complete candidate occurrence inventory or equivalent sufficient evidence, including ineligible occurrences and unresolved assignment.
4. Establish per-station population denominators independently of eligible intervals; do not impute unknown membership.
5. Define station target identity, comparison groups, limitations, and resolvable source references; agree API/AI projection.
6. Verify independent synthetic oracles and representative empirical scenarios; keep station waiting distinct from capacity assessment.

## 5. Acceptance and integration implications

The read-only analytical probe checks current domain fields, rejects unsupported workstation targets, exercises existing mining profiles, and confirms that L2 emits only activity assessments without mutating its source. It also checks the two hypothetical numerical coverage cases. It is not a proof of all real-world station semantics. The full inherited and detector regression must remain green.

No new application code or pytest cases are required for this feasibility checkpoint. The probe is a standalone diagnostic, not part of the conformance test count. The current accepted baseline is 2,649 conformance tests and one separately excluded diagnostic.

WP-M2-07/08 must make the unsupported station scope explicit in the service/API/UI/AI contract or documentation; an API schema that accepts a workstation target is not evidence that the implementation can produce one. Do not invent a workstation finding, mark station waiting as zero or reuse L3 status as the station-scope status. Existing activity L2 remains independent. Exact public status representation remains an integration question.

**Proposed HD-09 disposition:** feasibility analysis complete after diagnostic acceptance; station implementation deferred pending semantic and population prerequisites. HD-09 is not a solved station-attribution capability and formal group approval remains pending.

## References

- `docs/BOTTLENECK_DETECTION_IMPLEMENTATION_SPEC.md`, sections 9–10.
- `docs/PROCESS_MINING_VALIDATION.md`, section 6 (HD-09).
- `detection-contract-inspection.log` (WP-M2-06.1a).
- `detection-l2-06.7.Aohbec.log` (WP-M2-06.7 acceptance).
- `core/models/occurrence.py`, `core/models/mining.py`, `core/models/detection.py`, `core/models/detection_result.py`, `core/detection/l2.py`.
