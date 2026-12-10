# P05 — Bottleneck Detection Implementation Specification

| Document control | Value |
|---|---|
| Version | 0.1.0-candidate |
| Date | 2026-12-04 |
| Work package | WP-M2-06, Issue #22 preparatory experiments |
| Status | Proposed internal implementation specification; group review pending |
| Design baseline | `docs/DETECTOR_BASELINE.md` v0.1.0, commit `ebea1280918e8916d8dd6d4ff1fadfa8ee4d28dc` |
| Public interface reference | PR #10, `schemas/openapi_v0.2.json`, head `b4634429983c78970a89a0e1441b67f5dcaf2ad0` (open at inspection) |
| Inherited archive | `evidence.4A4WT9.tar.gz` |
| Archive SHA-256 | `9e5ce00bb1e084fa046a86b990490fe2972d7eb8d0b24b9c4ecd0d801ad0dc03` |

## 1. Purpose and status

P05 identifies observable process delay and waiting signals. This specification refines DB-01–DB-07 of the M1 proposed detector baseline for isolated implementation and feasibility experiments. It is not a ratification of those decisions, a public API contract, a production severity policy or a claim of empirical diagnostic accuracy.

The approved project direction includes process mining, a ranked report and separation of deterministic analysis from AI interpretation. The accessible decision-register snapshot updated on 12 November 2026 retains the exact quantitative detection rule as OPEN-01. Later ratification has not been established by this inspection.

The following terms distinguish evidence and implementation status:
- **Inherited verified behavior**: evidence from WP-M2-05 regression and contract inspection.
- **Candidate rule**: proposed behavior to implement and test in WP-M2-06.
- **Open integration decision**: requires explicit coordination or further evidence.

The inherited workspace has 2,279 passing conformance tests, one separately classified diagnostic probe, 99% overall coverage and 100% mining-package coverage. Ten analytical baseline profiles and their 120 outcome fingerprints were reproduced. No detector tests have yet been executed.

## 2. Scope and dependencies

The initial detector consumes the trusted, internally produced `MiningResult`. It neither reads CSV/XES nor resolves occurrences, invokes PM4Py, approves mappings, estimates resource capacity, executes simulations or calls an LLM.

| Category | Analytical input | Target | Scope |
|---|---|---|---|
| L1 — delay hotspot | `INTER_EVENT_GAPS` | Ordered source/target activity pair | Canonical event view |
| L2 — queue evidence candidate | `QUEUE_WAITING_TIME` | Activity | Resolved occurrence view |
| L3 — capacity bottleneck hypothesis | Capacity evidence | Not emitted | Reserved; not assessed |

Processing duration, case spans and resource grouping remain contextual KPIs, not ranking weights or triggers. Positive wait is not proof of persistent congestion, and a long gap is not necessarily waiting. A long processing duration alone does not demonstrate a capacity constraint.

The detector processes the complete already analyzed log, not an arbitrary time-window slice. It must identify this scope without inventing observation boundaries or claiming that event timestamp extrema establish a complete operational window. Windowed detection is deferred until the upstream analytical populations and coverage can be defined for that window.

## 3. Inherited contract inspection

Source: `detection-contract-inspection.log`, recorded in WP-M2-06.1a; see its seven source fingerprints for the exact inspected models.

| Type | Reuse |
|---|---|
| `MiningResult` | Source of capability assessments, outcomes, population and log/mapping identity |
| `MetricSupport` | Quantitative coverage, distinct contributing cases, qualitative status and limitations |
| `DurationStatistics` | Count, descriptive mean, median, maximum, positive and zero counts |
| `TransitionPerformance` | Complete observed directed-gap population per transition |
| `ActivityPerformance` | Candidate-group count, eligible occurrence evidence and optional statistics per activity |
| `AdjacentGapEvidence` | Case, directed target, source/target indices and observed timestamps |
| `OccurrenceIntervalEvidence` | Eligible interval and resolved occurrence, including endpoint references |
| `MiningProvenance` | Quality provenance, execution capability report reference, view and algorithm identity |
| `AnalysisOutcome` | Distinct execution status, result and controlled failure code |
| `ResourceGroupingResult` | Event-level resource observations only; no established interval assignment |

Important invariants verified by source inspection:

1. `MetricSupport` separates numerical coverage from qualitative status. `available` requires a known, positive, completely eligible population. `partial` permits complete numerical coverage or an unknown denominator.
2. A completed outcome may contain an empty admissible numerical inventory. Completion does not imply evidence availability.
3. `TransitionPerformance` requires nonempty evidence; its denominator equals its observed gap count. A log with no adjacent pairs has an empty transition inventory, not fictitious zero-gap targets.
4. `ActivityPerformance` preserves activities with no eligible intervals; `statistics` is absent for an empty admissible population. Candidate group counts are not necessarily established population denominators.
5. The occurrence evidence contains endpoint references but no station assignment. Resource grouping describes canonical observations, not entire service occurrences.
6. Mining models are frozen and validated, but do not independently establish authenticity or application authorization.

## 4. Input and trust boundary (candidate)

Initial internal interface: a trusted `MiningResult` plus a versioned detection policy. The final function and type names are to be established in WP-M2-06.2–06.3.

The trusted application path constructs the input via `run_mining` after authorized ingestion. No client-supplied serialized internal `MiningResult`, arbitrary mapping context or external provenance claim should be treated as authoritative. Validate model/contract consistency at the appropriate boundary. Do not equate Pydantic validation, a checksum, or object immutability with authenticity.

Retain the original and execution capability-report references, canonical log fingerprint, mapping revision fingerprint and available quality provenance. A source-log fingerprint alone does not identify a particular analytical execution: bind the detection result to the exact trusted mining artifact or a versioned digest of its canonical serialized representation. The application service is responsible for binding and authorization. The specific artifact identity mechanism is an open integration decision (WP-M2-07).

Avoid repeated full mining-result copies or validation round-trips inside the trusted service without a justified need. Never disable checks at external trust boundaries to improve benchmark results.

## 5. Policy (DB-03, DB-04)

Candidate policy version: `0.1.0`. Default `min_observations=3`, `min_distinct_cases=3`; both strict positive integers, independently configurable. Overrides must be recorded before evaluation, with the rule and exact configuration. These guardrails are not significance thresholds.

For target g, use:
- n: eligible observations in the inherited metric support.
- c: distinct case IDs contributing eligible observations.
- N: inherited denominator, nullable.
- x_i: eligible nonnegative duration in integer microseconds.
- S = sum(x_i); mean in seconds = S / (n * 1,000,000) for n > 0.

Support requires n >= min_observations AND c >= min_distinct_cases.
A supported positive signal additionally requires S > 0.

No fixed top-k, minimum coverage ratio, absolute or relative duration threshold, composite score, statistical significance, automatic severity or confidence probability is introduced.

## 6. Exact ranking

`DurationStatistics` is represented in floating-point seconds, while both interval evidence models expose integer `duration_microseconds`. Reuse the descriptive statistics and support; derive only the exact ranking numerator from the already resolved evidence. Do not rerun discovery, endpoint resolution or full statistical aggregation for this purpose.

Compare two means using exact integer arithmetic: S_a*n_b versus S_b*n_a (or `fractions.Fraction(S, n)`). Equality is exact; do not use rounded floats or a tolerance to assign ties. Test distinct rational means that round to the same floating-point value and equal means with different sample counts. Python integers avoid overflow in the cross-product; public display values may be rounded but ranks must not be reconstructed from them.

Store sufficient exact score information internally (integer total microseconds and nonzero sample count n, including zero-valued intervals) or retain a resolvable link to it. Do not serialize a `Fraction` as an unspecified public JSON number. A zero total is valid with nonempty observations; absent statistics is different.

### 6.1 Unfiltered reference comparator

Use all nonempty directed-transition gap inventories in the same canonical view. Rank descending arithmetic mean without minimum-support filtering, including zero means. Retain all targets, counts, limitations and ties. This is a separate evaluation artifact, not a supported bottleneck report or a diagnosis. No waiting inference.

### 6.2 Supported L1 and L2 rankings

L1: one target per ordered transition; use observed adjacent gaps only.
L2: one target per activity; use independently eligible correlated queue-entry/service-start intervals only.

A target must have admissible evidence, meet both support thresholds and have a strictly positive exact mean to receive a supported rank. Retain descriptive statistics and support for other targets. If exactly one eligible waiting interval is positive, annotate isolated positive-wait evidence, not persistent congestion.

Use dense ranks: 1, 1, 2 for equal largest means followed by a smaller one. Within a group, sort exact score descending; use exact lexical target identity only to stabilize display for ties. Never compare ranks between different groups. Report rank 1 as the largest supported positive mean in that group, not abnormality, causal attribution or global priority.

### 6.3 Coverage and comparability (candidate refinement)

Keep quantitative coverage class separate from qualitative status:
- `full`: known positive denominator and n=N.
- `partial`: known positive denominator and n<N.
- `unknown`: denominator absent. Empty known population has no defined ratio and no supported rank.

For supported rankings use two internal comparability classes:
- `full`: quantitative full AND evidence status `available`.
- `restricted`: evidence status `partial`, including known partial, unknown and full numerical coverage with qualitative restrictions.

This is a candidate refinement of M1's full versus partial/unknown partition. Retain all original limitations and coverage, including log-level conservative restrictions for L1. Do not upgrade a restricted target on the basis of n=N. A partial target can receive a restricted-group rank if admissible and sufficiently supported; no extrapolation.

Group by metric, target kind, analytical view, analyzed scope/window and comparability class. L1 and L2 never share a ranking group. The public PR #10 coverage vocabulary differs from the internal restricted group; see section 10.

## 7. Outcome semantics (DB-05)

Preserve three independent concerns: inherited capability evidence status, inherited execution status, detector decision/ranking status.

| Target condition | Candidate internal ranking status | Rank |
|---|---|---|
| No admissible intervals | `unavailable` | None |
| Nonempty admissible intervals but n or c below threshold | `insufficient_support` | None |
| Both thresholds met, exact total zero | `no_positive_signal` | None |
| Both thresholds met, exact total positive | `ranked` | Positive integer within group |

Check support before zero-signal classification. A target with a single zero interval remains insufficiently supported. Do not confuse zero with unavailable. No candidate is emitted for unavailable, insufficient or zero-only targets. Candidate inventory is a projection of ranked assessments, not a separate independently editable inventory.

At the level/report scope retain the source execution outcome and evidence assessment:
- completed, empty gap inventory: no admissible L1 observations; preserve global reason and zero pair denominator where known.
- completed, unavailable waiting inventory: retain unavailable activity assessments.
- failed: level analysis failed, retain sanitized source failure code; no fabricated target assessments.
- skipped unavailable: unavailable, no invented targets.
- skipped not implemented: not assessed, no invented targets.
- L3: reserved/not assessed; preserve capacity capability availability and implementation status separately; no automatic L3 finding.

A successful L1 result must survive a recognized independent upstream L2 failure, and vice versa. Unexpected infrastructure failures must not be silently relabeled as absence of candidates.

Proposed level summaries report counts of ranked, insufficient, zero-only and unavailable targets plus the execution status. Mixed outcomes are reported explicitly; a level with a ranked target does not erase its other abstentions. A single global success flag or empty candidates list is insufficient. Exact level-summary vocabulary will be finalized in the domain-model checkpoint.

## 8. Internal result contract (logical proposal)

Avoid making public HTTP classes dependencies of the deterministic core.

- `DetectionPolicy`: rule/configuration version, strict minimum observations and distinct cases.
- Typed target: directed transition (source and destination) or activity, preserving labels verbatim. Station variant deferred.
- Target assessment: evidence category, metric, typed target, inherited support, descriptive statistics or None, exact score metadata where defined, ranking status, group identity and nullable rank; source evidence reference and additional detection-specific limitations.
- Ranking group: metric, target kind, view, scope and comparability class. No independently authored duplicate ranking list required.
- Level assessment: source capability and execution status, controlled failure reason if applicable, full target assessment inventory and derived counts.
- Reference comparator: separate inventory of unfiltered L1 ranks and support.
- Integrated result: policy, provenance, reference comparator, L1/L2 assessments, L3 reserved assessment; derive findings from ranked targets.

A typed target identity and exact mining-artifact association can locate the source analytical result and its evidence. Avoid repeating entire evidence tuples for every finding and reference-comparator entry. Evidence references must be resolvable, not arbitrary labels; authorize retrieval at the application/API boundary. Exact identifier generation and public artifact URLs are deferred to integration design.

Candidate invariants: reject duplicate targets, mismatched category/metric/view/target kind, rank without eligibility, inconsistent group membership, non-dense ranks, inconsistent tie handling, impossible score/count/status combinations and provenance mismatch. Validate against the supplied trusted mining result before treating the output as verified; standalone model consistency does not prove source fidelity.

## 9. Station-level feasibility (HD-09)

Defer implementation until WP-M2-06.8. `ResourceGroupingResult` explicitly does not establish assignment of a resource to a complete occurrence. Joining `source_event_indices` to resource observations can identify recorded event-level resource labels; it cannot by itself establish the station at which queue waiting occurred.

A station mode requires confirmed station semantics, a justified occurrence-to-station attribution rule, handling of missing and conflicting labels, and candidate denominators by station including ineligible occurrences. The eligible interval inventory alone does not contain all ineligible occurrences. A machine or operator ID is not a station ID by default.

If these prerequisites are unavailable, explicitly abstain from station ranking. Activity-level detection remains available independently. Do not fabricate station coverage using eligible observations as the entire denominator.

## 10. Public API and AI coordination

PR #10 head `b4634429983c78970a89a0e1441b67f5dcaf2ad0` already provides:
- `BottleneckTarget`: activity, transition or workstation, target name and optional source activity/station ID.
- `EvidenceCategory`: `L1_delay_hotspot`, `L2_queue_candidate`, `L3_capacity_hypothesis`.
- `RankingStatus`: ranked, insufficient_support, no_positive_signal, unavailable.
- `SupportPolicy`: policy version, minimum observations and minimum distinct cases.
- `RankingGroup`: metric, target type, view and window references, coverage class.
- Nullable severity, median, maximum, positive-wait fraction and evidence references.
- `TimeSemantics`: observed_inter_event_gap, processing_duration, queue_waiting_duration, throughput_duration, not_applicable, unknown.

These are observed schema features, not a claim of runtime validator correctness or approved interoperability.

| Mapping | Candidate integration rule |
|---|---|
| L1 target | transition; source_activity=source; target_name=destination |
| L2 target | activity; target_name=activity; no inferred workstation |
| Primary mean | seconds, derived from observed endpoints, correct time semantics |
| Support policy | exact configured values and version |
| Numeric coverage | n, N or null, ratio if defined; do not use total log cases as occurrence denominator |
| Qualitative status | preserve separately from numeric coverage and ranking status |
| Severity | null/omitted, pending a reviewed policy |
| Case support | distinct contributing cases; not automatically affected cases |
| Evidence | authorized artifact references, not indiscriminate raw case IDs |

Open coordination questions:
- API `CoverageClass` is full/partial/unknown; candidate internal groups are full/restricted. Agree how to project qualitative restrictions with full numeric coverage and mixed restricted targets without silently changing ranks. Options: explicit group class extension, or an explicitly approved split into separate public-compatible ranking groups at detection time. Never label a restricted rank as full or recompute ranks independently in UI/AI.
- Preserve level-specific failed/not-assessed status and empty-inventory reasons; `RankingStatus` alone cannot encode these. Determine the reviewed response-level representation.
- Distinguish derived metrics, capability status and execution status. Resolve analysis/view/window/configuration/evidence references against trusted artifacts.
- Decide whether the public candidate list includes non-ranked assessments or exposes a separate inventory. A list of ranked findings alone is ambiguous.
- Define artifact identity, retrieval and access control at WP-M2-07/08; do not expose all analytical evidence by default.
- AI may explain deterministic findings and limitations; must not modify ranks or promote L1/L2 to L3. Human review/publication remains separate from analytical eligibility.

No public schema changes are authorized by this internal candidate.

## 11. Verification plan (DB-07)

The following are design oracles, not executed tests. Use independent exact arithmetic and known expected targets; reconstruct or inspect archived fixtures and confirm mapping semantics before using them.

| ID | Expected result |
|---|---|
| DV-01 | EXP-02: unfiltered leader Fresatura→Fresatura 2520 s, n=1; supported leader Fresatura→Saldatura 2130 s, n=c=4 |
| DV-02 | EXP-06 one CNC: mean wait 1050 s, n=c=8, positive fraction 7/8; no automatic L3 |
| DV-03 | EXP-06 two CNC: supported zero waits, no L2 candidate |
| DV-04 | EXP-07 A/B: known affected activity ranked by wait, 1650 s, n=c=12 |
| DV-05 | EXP-07 C: processing 1200 s and zero waits; no L2 candidate |
| DV-06 | EXP-08: temporary peak 202.5 s and overload 1050 s; signals only, no automatic persistence or L3 |
| DV-07 | Completion-only singleton-case fixture: descriptive gaps, waiting unavailable, no supported ranks |
| DV-08 | Partial waiting: preserve eligible/excluded population, enforce support, no imputation |
| DV-09 | Multiple observations in one case: distinct-case guardrail |
| DV-10 | Equal positive means: shared dense rank and stable display |
| DV-11 | Missing/ambiguous/contradictory endpoints: restricted/unavailable metric, no clipped duration |
| DV-12 | Case boundaries and timestamp ties: no cross-case gaps, retain ordering limitations |
| DV-13 | Waits [0,0,9] s from three cases: mean 3 s, positive fraction 1/3, isolated signal |
| DV-14 | Full and restricted evidence: separate ranking groups |
| DV-15 | Missing capacity evidence or simulation alone: no automatic L3 |

Additional candidate tests: strict policy integers (including rejecting booleans); unknown denominator with eligible support; full quantitative coverage with qualitative restrictions; exact rational ties and float collisions; all-zero versus empty; independent recognized failures; non-ranked target preservation; wrong evidence references and altered ranking fields; deterministic order under different hash seeds; JSON round-trip; CSV/XES semantic equivalence with distinct provenance; inherited 2,279-test regression. Assess no recomputation of mining algorithms.

Independent synthetic evaluation should separate known delay/wait signals from known capacity mechanisms, calibration from evaluation, false positives/negatives from abstentions and evidence coverage. Ranking metrics are meaningful only with a justified target oracle. Historical EXP scenarios are useful regression oracles, not independent proof of empirical accuracy.

## 12. Performance and limitations

WP-M2-05 benchmarked up to 30,000 canonical events in synthetic workloads. The largest result was approximately 42.81 MiB; median ingestion + mining ranged from 3.30 to 8.75 s at that size, excluding serialization and round-trip. No production SLA is established.

Detector ranking can reuse existing populations and scan eligible intervals for exact score construction (linear in interval count, plus sorting target groups). Do not duplicate raw evidence unnecessarily. Measure detector-specific runtime, output size and memory separately from inherited mining. Long traces, cardinality, concurrency and real plant workloads remain unverified.

HD-08 (application trust boundary) remains open; HD-09 (station attribution) requires feasibility analysis. This specification does not solve those issues by introducing a new model.

## 13. Checkpoints and acceptance

| Checkpoint | Candidate deliverable |
|---|---|
| 06.2 | Internal domain models and validation |
| 06.3 | Configurable support policy |
| 06.4 | Exact-score reference comparator |
| 06.5 | Evidence eligibility and coverage classification |
| 06.6 | Supported L1 |
| 06.7 | Supported activity L2 |
| 06.8 | Station feasibility and explicit abstention if unsupported |
| 06.9 | Ranking, limitations and abstention invariants |
| 06.10 | Integrated detector |
| 06.11–06.13 | Independent oracles, synthetic evaluation, regression and hardening |
| 06.14 | Performance characterization |
| 06.15 | Documentation and verified evidence archive |
| 06.16 | Group review and integration, subject to approval |

The exact partition may change to avoid redundant implementation checkpoints. Maintain all 2,279 inherited conformance tests and the separate diagnostic probe. Report new test counts only after execution. No new application code or formal approvals are claimed by this document.

## References

- M1 `docs/DETECTOR_BASELINE.md`, commit `ebea1280918e8916d8dd6d4ff1fadfa8ee4d28dc`, sections 3–9.
- M1 `docs/CANONICAL_EVENT_LOG.md`, same commit, SC-07.
- PR #10, head `b4634429983c78970a89a0e1441b67f5dcaf2ad0`, `schemas/openapi_v0.2.json`.
- Shared decision register, accessible snapshot updated 2026-11-12, DEC-01, DEC-04, OPEN-01/02.
- WP-M2-05 `docs/PROCESS_MINING_VALIDATION.md`, evidence archive and baseline reports.
- WP-M2-06 `workspace-recovery-verification.log`, `inherited-baseline-regression.log`, `inherited-baseline-conservation.log`, `detection-specification-inventory.log`, `detection-contract-inspection.log`.
