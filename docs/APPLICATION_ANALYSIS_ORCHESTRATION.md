# WP-M2-07.6 — Deterministic Analysis Orchestration

Candidate implementation; not a ratified API contract or production service.
`DeterministicAnalysisService.create_analysis(command, *, context)` implements
one existing `AnalysisService` operation. The seven registration/mapping
operations remain in their accepted services. Read operations and facade
composition are deferred to WP-M2-07.7/07.8. No Core or Protocol change.

## Trusted execution

Configure one consistent repository, authority and reader registry at the
server composition root. The command carries only the exact revision and two
independent approval/grant references. The policy is a trusted constructor
setting (default DetectionPolicy 0.1.0, minimum 3 observations and 3 cases),
never client input. The full observed log is analyzed. Returning the summary
requires READ_ANALYSIS in addition to EXECUTE_ANALYSIS. Evidence descriptors
are summary metadata; direct evidence queries require their own permission in
07.7. This is a conservative candidate access policy requiring team review.

1. Validate command, resolve the independently trusted approval/grant, check
   access and retrieve immutable source/profile/mapping. Check the exact
   fingerprint, source bytes and parser settings against the stored profile.
2. Allocate unique opaque analysis and revision IDs and distinct artifact refs.
3. Run original IngestionService with request-scoped providers. Stop on failure;
   check the canonical log and verified mapping context. No downstream calls.
4. Run original run_mining once; its internal assessment is not repeated.
   Check counts, fingerprints, capability refs and assessment provenance.
5. Run original run_detection on that MiningResult, with the exact mining ref
   and trusted policy. Check its provenance, scope, policy and level outcomes.
6. Assemble metadata, safe count KPIs, candidate bindings, definitions and
   evidence descriptors. Preserve all L1/L2 targets, not just ranked findings.
   Persist group IDs with complete Core group keys. Do not rank across groups.
7. Serialize immutable bytes and SHA-256s. Recheck read/execution authorization
   immediately before committing the complete snapshot with one repository call.
   Return only the typed report view, not the raw source or entire MiningResult.

## Snapshot inventory

| Role | Contents |
|---|---|
| canonical_log | CanonicalEventLog |
| quality_report | QualityReport |
| original_capability_report | Original evidence assessment |
| execution_capability_report | Projected implementation/evidence capability assessment |
| mining_result | MiningResult, all outcomes |
| detection_result | DetectionResult, all levels and targets |
| definitions | Version 0.1.0 dictionary keyed by definition refs |
| report | Version 0.1.0 normalized report envelope |

The report envelope has `metadata`, `metrics`, `candidate_bindings`,
`ranking_groups` (group ID to full RankingGroupKey), and `evidence`. It does not
repeat the large detection/capability artifacts. A future query service must
load and validate the referenced typed models before reconstructing the view.
Reference IDs are scoped to one result revision; the canonical semantic hash
is intentionally distinct from the artifact's raw serialized byte SHA-256.
Serialization is strict JSON (sorted keys, no nonfinite floats). The UTC
metadata timestamp is captured during report assembly, before publication;
it is not a precise transactional commit time. UUIDs and timestamp metadata
are intentionally execution-specific, not reproducibility invariants.

Initial KPI catalog: event_count and case_count only, exact counts with count
unit, derived status, explicit method and canonical-log evidence descriptor.
No automatic throughput claim, no severity, no L3 capacity finding, no global
ranking. Evidence descriptors identify stored artifacts, not individual raw
intervals or external download URLs. Candidate bindings retain exact category,
target identity and original group; no ID is assigned to a nonexistent target.

## Failure handling

Recognized independent Core failures may yield a coherent internal
`completed_with_failures` snapshot, preserving all successful/failed/skipped
outcomes and limitations. `completed` does not mean all capabilities are
implemented or all evidence available. Do not project partial failure to the
M1 public status until agreed. Fatal ingestion, integration, assembly,
authorization and pre-publication storage failures return sanitized
ApplicationError and no committed result in the current repository. The
bounded failed-attempt deque (256 entries) is server-only and contains attempt
ID, stage and error code, not source rows or raw exception messages. It is not
a durable audit. Trusted storage implementations must obey the atomic commit
contract, including not raising a failure after successful publication.

## Limits and candidate decisions

- Volatile single-process repository and identity; no database, distributed
  transaction, resource quotas, durable audit or HTTP authentication.
- Final read and execution checks are sequential, not atomic with the commit;
  revocation between the final check and publication remains open (07.9).
- No revocation-driven cancellation of an already running analysis.
- Grant reuse within its original actor/session/revision remains a candidate
  policy from 07.3; each successful execution allocates a new analysis ID.
- Metadata and evidence access policy, public projection and capability/KPI
  catalog require review; evidence descriptors do not confer access.
- Internal trust is assumed for the original Core services. Boundary provenance
  checks are not a second mining algorithm or proof of arbitrary untrusted data.
- Storage/memory cost of serializing and rechecking large results is unmeasured.
- No changes to FastAPI or Streamlit. No new dependencies.

## Verification

Thirty new tests cover CSV/XES workflow, artifact and definition bindings,
ranked and unranked targets, explicit queue evidence, profile configuration,
server policy, exact service invocation count, invalid source, forged refs,
permissions, revocation, tampered provenance, coherent partial failure, fatal
errors, commit failure, retries, concurrent analysis IDs and storage isolation.
Tests in the package use the original Core and real PM4Py in the pinned Docker
image. Local preparation lacked PM4Py: a temporary, unshipped structural test
double for `discover_dfg` and `get_variants` was used for local execution. The
local 331 passing application tests do not establish real PM4Py integration.
The Docker acceptance gate is required before marking 07.6 accepted.
