# WP-M2-07.2 — Artifact repository and revision management

**Status:** experimental candidate; not an approved storage policy, public API or operational authorization service. The shared Protocol 0.1.0-draft and accepted WP-M2-07.1 are unchanged.

## Internal port

`ArtifactRepository` exposes eight internal operations: save/get dataset, save/get mapping, get mapping document, commit/get analysis, get artifact. `InMemoryArtifactRepository` is a replaceable, process-local implementation. It has no transport dependency, filesystem paths, network calls or external database.

| Record | Stored identity and invariant |
|---|---|
| `DatasetRecord` | Dataset ID and exact source SHA-256; immutable source bytes, declared format, scoped profile attributes, versioned parser configuration bytes and SHA-256. A dataset/profile ID cannot be overwritten. |
| `MappingRecord` | Dataset ID, mapping ID/version/contract version and document ref; canonical proposed mapping bytes and Core fingerprint. Exact replay of the same record is permitted; replacement with another document or altered content is rejected. |
| `AnalysisSnapshot` | One committed result per analysis ID; exact result revision, original command refs, source-bound mapping fingerprint and complete artifact inventory. |
| `ArtifactBlob` | Role, opaque revision-local ref, immutable bytes and SHA-256. Unique roles and refs within a result. |

Read operations recheck relevant stored source and mapping identities, checksums and inventory. Profiles preserve CSV column and XES trace/event scopes; the same XES attribute name can occur in two scopes. Profile consistency with actual source columns is the responsibility of WP-M2-07.4. The repository records parsing configuration but does not choose how a mapping differing from the initial profile is handled; G-01 remains open for service-level review.

Mapping bytes are revalidated with the original Core model and `prepare_mapping_snapshot`; approval metadata injected into a proposal is rejected. Revision numbers must be positive but need not be consecutive. There is no mutable latest mapping alias. Confirmation/grant records and authorization remain separate (WP-M2-07.3/05). The source is not authenticated by a checksum.

## Atomicity and read semantics

The reference implementation uses a single reentrant lock and publishes each record only after validation. The result is published with one dictionary assignment; a rejected snapshot creates no readable result. Duplicate commits for the same analysis ID fail, including an exact replay. Optional omitted result revision means the one committed revision, not a moving latest pointer. A different explicit revision fails. Artifact references resolve only relative to the selected analysis/revision. References are identifiers, not credentials. The caller allocates IDs and must ensure ownership/access decisions at the application boundary.

The candidate result inventory requires eight roles: canonical log, quality report, original capability report, execution capability report, mining result, detection result, definitions and report. This is an internal storage convention, subject to reconciliation during orchestration and projection. Distinct capability roles cannot share an artifact ref. An artifact is an immutable byte payload, not necessarily a validated JSON document: tests deliberately use placeholder bytes to exercise storage invariants. Successful storage is **not** evidence of successful analysis, valid provenance, authenticated confirmation or authorization. Full cross-result semantic validation, safe typed projection, evidence descriptor bindings, approval/grant validity and failed-attempt audit are deferred to later increments. `get_artifact` is an internal port, not the public `get_evidence` method and must not be exposed as a raw download route.

## Verification and limitations

59 new focused cases cover round trips, scope and identity isolation, malformed records, mapping collisions, immutable values, revision pinning, incomplete/corrupt inventory, failure atomicity, read-time integrity checks and same-ID concurrent writes. The existing 80 domain cases are preserved. Tests use synthetic records. Concurrency checks are single-process only, not a durability or workload benchmark. No authorization is implemented or bypassed: this port must remain inaccessible to clients, and only trusted application code may call it after applicable checks.

Storage is volatile; no restart recovery, multi-worker sharing, retention, access-control implementation, storage quotas or encryption at rest. The single lock and repeated checks (including hashing large artifacts) favor simplicity and fail-closed consistency over throughput. No performance guarantee. Frozen dataclasses with immutable fields prevent ordinary accidental mutation, not adversarial code execution in the same process. A filesystem or database implementation would require independent conformance tests and a reviewed persistence/security policy. The 50 MiB source-size limit is inherited from domain validation. No changes to Core, FastAPI or shared Protocol.
