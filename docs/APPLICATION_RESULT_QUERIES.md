# Application Result Queries — WP-M2-07.7 (candidate)

## Scope

`ResultQueryService` implements the six remaining read methods of the
unchanged 0.1.0-draft application protocol. It loads a committed snapshot
and reconstructs typed views, not a public REST DTO. No source parsing,
ingestion, mining or detection is executed by a query.

| Operation | Return view |
| --- | --- |
| get_analysis | AnalysisMetadata |
| get_analysis_report | AnalysisReportView |
| get_bottlenecks | BottleneckView |
| get_kpis | KPIView |
| get_frequency_dfg | FrequencyDFGView |
| get_evidence | EvidenceDescriptor |

## Authorization and revision binding

Authenticate before internal lookup. Resolve by analysis ID to obtain
the stored dataset scope, then check READ_ANALYSIS before reporting a
requested revision mismatch or reconstructing the report. Direct evidence
lookup also requires READ_EVIDENCE. Check permissions again after
deserialization. Omitted revision resolves the one committed revision;
there is no mutable latest alias. An ingestion grant controls execution,
not later historical reads; read permissions and an active trusted
identity are required at query time.

READ_ANALYSIS permits the report including its revision-local evidence
descriptor inventory, consistently with create_analysis in 07.6.
READ_EVIDENCE is an additional gate for direct descriptor lookup, not
a rule that hides descriptors in reports. No raw artifact download is
provided. Internal detection models may contain structured evidence
and must not be blindly serialized as HTTP DTOs.

Repository lookup currently verifies checksums before dataset ACL evaluation.
It may distinguish unknown IDs, corrupted snapshots, and known but denied
IDs to an authenticated caller. A separate minimal scope resolver and
uniform public error policy are required before production deployment.
Rechecking permissions does not close the final check/return race.

## Reconstruction and integrity

The internal report envelope is versioned 0.1.0 and must round-trip to
the canonical JSON bytes written by 07.6. TypeAdapter resolves the
core annotations without changing the shared protocol module.
All eight roles must be present. Repository checksums and immutable
records are prerequisites. Validate metadata identity and approval reference,
quality and capability provenance, domain-separated canonical log digest,
mining and detector references and counts, outcome and limitation inventory,
definitions (reference inventory, policy, rule and observation scope),
candidate and ranking-group bijections, and evidence references.
Persisted identifiers are returned unchanged; ranks are not recomputed.

The query service does not recreate or authenticate the original human
approval, revalidate every source event, or prove that arbitrary
self-consistent artifacts are genuine. The canonical-log digest check
relies on 07.6 canonical serialization. No signature or hostile-storage
security guarantee is made.

## Analytical semantics

Preserve the complete detector target inventory including insufficient
support, zero signal and unavailable evidence. Preserve L1 and L2 groups
separately, with L3 not assessed. The initial KPI catalog remains
event_count and case_count; no temporal aggregate is introduced here.
DFG comes directly from the persisted frequency outcome, including its
provenance and support. Completed graphs with no transition are not
failed graphs. Failed/skipped outcomes have no graph, and preserve the
failure code or skip status. Evidence responses are descriptors only.

## Operational limitations

Each query reloads and validates the whole committed analytical snapshot.
This is conservative, but potentially expensive for large mining results.
Measure the read path during hardening before choosing caching or smaller
projections. Volatile storage, process-local locks, demo identity and
explicit ACL provisioning remain limitations of the previous increments.
No public REST errors, API schema, worker architecture or persistent
backend are approved by this implementation.

## Validation

57 focused cases cover CSV/XES round trips, all six query permissions,
revision and evidence scoping, session revocation, final permission recheck,
historical reads, mutation isolation, DFG failure versus empty transition
inventory, L1/L2 ranking preservation and fault injection into stored
artifacts (including recomputed checksums). The full local application
suite is exercised with a temporary PM4Py discovery double if the
library is absent. That double is not part of this package. The locked
Docker acceptance must execute real PM4Py 2.7.23.11, preserve all 3,200
previous node IDs, collect 3,257 cases and pass 3,256 (one historical
diagnostic deselected).
