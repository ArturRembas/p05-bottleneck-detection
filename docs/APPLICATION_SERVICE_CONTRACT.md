# P05 — Application Service Contract

**WP-M2-07.0 · Candidate v0.1.0-draft · 10 December 2026**  
**Status: PROPOSAL — for group review. Not a ratified API change or an implemented service.**

## 1. Purpose, baseline and scope

This contract defines a synchronous, typed application port between the deterministic core (WP-M2-02–06) and FastAPI (WP-M2-08). It also enables subsequent Streamlit and AI integration without duplicating analytical logic. It is intended to let the API developer implement adapters and test them against a fake while the real service is implemented in parallel.

| Reference | Basis |
|---|---|
| `master` at `42b5c81feb8d480f4ba1346aa2a1431764ea6986` | M1 OpenAPI 3.1 scaffold, API schema version `0.2.0`, PR #10; `api/main.py`, `api/schemas.py`, `docs/API_ALIGNMENT_M1.md` |
| `P05-WP-M2-06.15-review.xrw9qm2g.tar.gz` | Accepted isolated Core candidate; SHA-256 `16a99a0b22540f8a689565a96fe0b30fdd464394c70d3032e89d47f77313bfba` |
| `detection-dependency-inspection-06.16b.oYUAPu.log` | Captured M1 API source and alignment document; SHA-256 `04e7a3777a2c23fa03d5e5eb3ce4f39c629c57765b025a6949648cb87b89964a` |
| Issue #22 | Proposed M2 scope and acceptance criteria; group approval is separate from experimental acceptance |

The archived Core manifest (202 entries, including 173 candidate files) was verified in preparing this draft. The API mapping uses the captured M1 source at the stated commit, not an assertion that the current remote branch is unchanged. The earlier combined regression (2,868 conformance cases) establishes coexistence, not an operational integration. No change to those sources is part of this package.

**Included:** source registration and minimized profiling, stored mapping draft and proposal, explicit human confirmation, separate ingestion authorization, deterministic analysis, authorized immutable report queries, DFG and evidence descriptors. **Excluded from this increment:** native OCEL, capacity/L3 inference, workstation attribution without reviewed evidence, simulation, RAG/LLM execution, countermeasure approval, publication, BPMN export, production identity infrastructure, arbitrary time windows, background jobs. These are candidate scope boundaries, not new official course requirements.

The companion `application/application_service_protocol.py` is the proposed typed Python contract; `APPLICATION_SERVICE_API_MAPPING.md` reconciles it with actual HTTP endpoints, including unresolved differences.

## 2. Boundaries and responsibilities

```mermaid
flowchart TD
  U[Streamlit] --> H[FastAPI adapter - M2-08]
  A[AI layer] --> H
  H --> P[AnalysisService port - M2-07]
  P --> T[Trusted identity / access policy]
  P --> R[Artifact and revision repository]
  P --> I[IngestionService]
  I --> M[run_mining including quality and capability assessment]
  M --> D[run_detection]
  I --> R
  M --> R
  D --> R
```

| WP-M2-07 | WP-M2-08 |
|---|---|
| Validate source bytes, compute hash, persist and profile | Bound multipart read, content/format validation at transport edge |
| Store and resolve TASK-03 documents; validate and confirm revision | Parse M1 public DTOs and convert to application commands |
| Authorize each operation, resolve trustworthy approval and ingestion grants | Obtain identity from a trusted server-side identity adapter, never request JSON |
| Run Core and commit immutable artifact bundle | Inject `AnalysisService`; translate errors and project internal read views to public DTOs |
| Persist identity, provenance, reference definitions and query projections | Serialize public responses; test adapters and HTTP contract |

No FastAPI dependency in the application port. No Core orchestration, storage, policy bypass, ranking or analytical recomputation inside the route handlers. CPU-bound synchronous calls must not execute directly on an async event loop: use synchronous handlers or a controlled worker/thread offload, with bounded concurrency. This is not a decision to introduce a background job system.

## 3. Identity, storage and lifecycle

Opaque server-generated IDs and references are identifiers, never bearer credentials. SHA-256 identifies bytes, not authority. Every access resolves the referenced object and verifies owner/access policy, expected kind, parent binding, integrity, exact revision and current authorization before returning or consuming it. Unauthorized and non-existent resources may be intentionally indistinguishable to external callers (see API mapping).

| Entity | Identity / binding | Invariant |
|---|---|---|
| Dataset | `dataset_id`, `input_sha256`, format | Immutable exact uploaded bytes; a changed file creates a new identity. No cross-user deduplication disclosure. |
| Structural profile | `profile_ref`, dataset identity, profiling config | No raw rows/values; scoped attribute names, deterministic order; recorded parser settings. |
| Mapping draft | dataset identity, mapping ID/version, contract version, versioned revision fingerprint | A revision key cannot be reused for altered content. Store validated canonical bytes; no trust from embedded `approval`. |
| Confirmation | approval ref, mapping fingerprint/version, input hash, human actor, server UTC time, state | Bound to exact immutable proposal; active/revoked/superseded stored by trusted provider. |
| Ingestion grant | separate ref, exact dataset/revision/fingerprint, approval ref, actor/action scope | Independently authorized and rechecked immediately before ingestion; never generated just because mapping is confirmed. |
| Analysis | `analysis_id`, exact input, confirmed mapping, selected server-side configuration | New execution gets a new ID; no overwrite of historical results. |
| Result | `analysis_id`, `result_revision`, artifact inventory and immutable definitions | One committed internal result per analysis ID in v0.1; no moving “latest” alias. |
| Evidence | result revision, `evidence_id`, artifact ref and verified selection | Same result revision only; underlying data not returned by the descriptor query. |

Candidate storage: server-local artifact repository behind a typed implementation boundary; an in-memory implementation is suitable for unit tests, a local filesystem/metadata implementation is a possible demo choice. Persistence mechanism, access model, retention, recovery and concurrent revocation policy require review. At minimum the M2 demo must not expose arbitrary paths or allow clients to invent server records; uncommitted artifacts must not be visible. Frozen Python models are not deeply immutable: store validated canonical serialized snapshots and reconstruct/defensively copy when needed. Protect uploaded data, sensitive labels, access logs and raw evidence; do not send raw logs to external AI.

## 4. Dataset registration and profile

`register_dataset(RegisterDatasetCommand, context=...) -> DatasetProfileView` receives immutable source bytes and an explicit CSV/XES format. The existing transport accepts only `.csv` and `.xes`, with a 50 MiB limit (`50 * 1024 * 1024`); repeat the byte size, nonempty and format checks in the application boundary. Do not rely solely on extension or client MIME type. Compute the hash from actual bytes; never accept a client hash as source identity. Allocate ID and persist source/profile only after successful validation of the supported profile. `get_dataset_profile` resolves the same dataset identity, never an arbitrary path.

The accepted Core provides `SourceReaderRegistry.read(source_bytes, source_format, *, csv_settings=None)` and controlled CSV/XES readers. CSV requires explicit `CsvParsingSettings`; the upload HTTP endpoint has no parser options. **Candidate v0.1 default for initial structural profiling:** UTF-8, comma delimiter, double-quote quotechar, header required; record a versioned `profiling_config_ref`. Use no guessed semantic interpretation. If profiling fails under these settings, report a structured error; non-default CSV profiling configuration requires an agreed extension/alternative before broader format claims. The mapping's actual parser settings are validated independently; never treat a preliminary profile as authoritative for a different parser configuration. XES must preserve trace vs event attribute scope and use the accepted restricted reader; no claim of full XES standard support.

The internal `ProfileAttribute(scope, name)` preserves distinctions, including identical names in trace and event scopes. The existing API `DatasetProfile.attributes: list[str]` cannot directly encode scope; candidate lossless string convention is `scope:name` (split at first colon; preserve full name), subject to agreement with UI/AI consumers. Until agreed, do not claim scoped XES mapping support through the public profile.

## 5. Mapping lifecycle

```mermaid
flowchart LR
  S[Stored dataset] --> D[submit_mapping: store proposed draft]
  D --> P[propose_mapping: V1/V2 validation]
  P --> V[get_mapping_document: exact proposal for review]
  V --> H[confirm_mapping: explicit human action]
  H --> G[request_ingestion_authorization: independent policy decision]
  G --> E[create_analysis: verify again and execute]
```

1. `submit_mapping` stores an `EventLogMapping` with proposed approval status, matching the registered source format/hash. Structural validation uses the original TASK-03 model, not an API replacement. An existing version can be returned idempotently only for the same content and authorized actor; reject conflicting reuse. New semantic content requires a new version. This is an internal operation; M1's proposal endpoint is reference-based and does not upload documents.
2. `propose_mapping` resolves the document ref under the dataset, revalidates structure, parses the source with the mapping's own CSV settings when applicable, and calls the existing `validate_mapping_semantics(raw_log, mapping)` for V2. A blocking diagnostic prevents proposal acceptance; warnings are retained. The successful result exposes the exact immutable proposal and diagnostics. V2 validates source selector availability and declared rules, not every event value; ingestion still performs full normalization and per-record validation. No confirmation or execution occurs here. `get_mapping_document` returns the accepted proposed snapshot for authorized human review, including diagnostics and fingerprint.
3. `confirm_mapping` accepts only the exact dataset/hash, mapping ID/version and contract version of a validated immutable proposal. Require a trusted authenticated human identity and an explicit decision on that revision; do not accept approval metadata from client or AI. Recheck access, bytes and semantic validation (or a trusted persisted result bound to exact bytes/config). Create server-side `TrustedApprovalRecord` and confirmed snapshot using server actor/time/ref, with atomic visibility. The Core's `snapshot_mapping` and `revision_fingerprint` (`p05:mapping-revision:v1`) must be reused; fingerprint deliberately excludes approval, so confirmation preserves semantic identity. Store the proposal separately. Require a new confirmation for any change of revision content; no auto-confirm on AI generation or upload.
4. Approval and grant lifecycle: `request_ingestion_authorization` is a separate application operation. Check current active approval, exact revision, actor permission and intended ingestion action, then create a trusted record only if allowed. The M1 API already requires `ingestion_authorization_ref` but defines no issuance endpoint. Define a controlled demo flow/approved endpoint separately; do not synthesize arbitrary refs or conflate confirmation with authorization. Human confirmation and grant may have different actors only if policy explicitly allows it. No implicit reuse across users, datasets, or revisions.

## 6. Synchronous execution and trusted providers

The existing Core entry points, verified against the accepted source archive, are:

```python
IngestionService(*, approval_reader, authorizer, source_readers, max_source_bytes=...)
IngestionService.ingest(source_bytes, mapping, *, authorization_ref, quality_report_ref)
# -> IngestionResult
run_mining(ingestion, *, capability_report_ref, execution_capability_report_ref)
# -> MiningServiceResult (quality_assessment, mining_result)
run_detection(mining, policy, *, mining_artifact_ref)
# -> DetectionResult
```

`ApprovalReader.get_approval(approval_ref) -> TrustedApprovalRecord | None` and `IngestionAuthorizer.is_authorized(IngestionAuthorizationRequest) -> bool` are actual Core ports; implement them against trusted persisted records and current request context. The latter requires explicit `True`; exceptions or missing/invalid records deny execution. Bind provider instance/request context to the current authorized actor, dataset and operation; the Core request alone does not carry an application dataset ID or authenticated actor context. Do not derive trusted records from the submitted mapping or treat a fingerprint as proof of approval.

`create_analysis(CreateAnalysisCommand, context=...) -> AnalysisReportView` is synchronous, consistent with M1 `POST /analyses -> AnalysisResultPayload`. Command fields mirror M1: exact revision, approval ref, ingestion authorization ref; no public policy override is present in M1. Select the reviewed server-side `DetectionPolicy` (candidate default `0.1.0`, min observations = 3, min distinct cases = 3); record its exact configuration. Do not add a silent client policy parameter. Proposed first scope is the full observed log, not arbitrary windows.

Execution sequence:

1. Authenticate and authorize request; resolve immutable source, confirmed mapping, active approval and grant. Recalculate content hash/fingerprint. Allocate analysis ID, artifact refs and definitions. Distinct original and execution capability refs are mandatory.
2. Call `IngestionService.ingest` with the trusted providers and persisted confirmed mapping. Require `is_successful`, canonical log and verified mapping context. No downstream calls on failure; return sanitized diagnostics.
3. Call `run_mining` once. It already calls `assess_quality_and_capabilities` and prepares shared analytical context; **do not call assessment again**. Store the quality report and both original and execution capability reports. Preserve outcomes (`completed`, `skipped_unavailable_evidence`, `skipped_not_implemented`, `failed`) separately from evidence eligibility and implementation status.
4. Call `run_detection(mining_result, policy, mining_artifact_ref=...)` on the actual trusted MiningResult. No direct input of MiningResult from client. Validate provenance refs, canonical hash, mapping fingerprint, counts, policy and actual artifact identity. Do not use the unfiltered comparator as supported findings.
5. Assemble metadata, safe query projections, capability outcomes, limitations, persisted candidate and group IDs, and revision-local evidence descriptors. Verify consistency and commit atomically. References become visible only after a successful commit and current authorization. Record failed attempts internally without fabricated report payloads. Storage failure must not expose a partly committed result. Retry is a new analysis ID, not reuse of an old result revision; grant reuse/expiry policy must be agreed.

### Partial failure disposition (candidate)

Recognized independent mining failures can coexist with valid results; `MiningResult.has_failures` / `DetectionResult.has_failures` support an internal `completed_with_failures` status for a coherent committed report. Preserve each failed/skipped outcome and explicit limitation. A fatal validation/storage/integrity error has no readable success snapshot; use `ApplicationError`, not an empty success report. Existing M1 report only has `completed`/`failed` and forbids KPIs/findings with `failed`. Candidate projection: map a coherent completed-with-failures snapshot to `completed` only after agreeing that it means *execution finalized*, not all metrics available; emit limitations and unavailable reasons, never falsify capability eligibility. Otherwise block that public projection until the group agrees on contract treatment. No new public enum is silently introduced.

## 7. Queries and projection invariants

| Query | Application return |
|---|---|
| `get_analysis` | Metadata and exact committed result identity |
| `get_bottlenecks` | `DetectionResult` (internal only), persisted candidate bindings and scoped evidence descriptors |
| `get_kpis` | Small `MetricView` projection and evidence |
| `get_frequency_dfg` | `FrequencyDFG` only for completed outcome; otherwise explicit execution status/reason and null graph |
| `get_analysis_report` | Combined authorized summary: source, both capability reports, outcomes, KPIs, detector, bindings, evidence and limitations |
| `get_evidence` | Authorized descriptor for a single evidence ID belonging to the exact result; no raw artifact download |

All getters resolve the same immutable committed snapshot. If `AnalysisRef.result_revision` is omitted (M1 routes supply only analysis ID), resolve the single committed revision; a mismatching explicit revision must fail. No rerun, mutable latest result, raw log dump or whole `MiningResult` transfer. Any evidence detail/pagination/raw retrieval needs separately approved scope and access policy; descriptors alone are not authorization tokens. An internal view is not a public DTO, and passing it directly into FastAPI serialization is prohibited.

### Detector projection

- Retain `l1.targets` and `l2.targets` (actual inventories). Proposed public `/bottlenecks` includes all actual assessed targets, retaining their ranking status; `DetectionResult.findings` is only the ranked subset. UI may default to ranked view but must distinguish unavailable/insufficient-support/observed-zero; absence of eligible evidence is not zero. No synthetic targets for skipped/failed levels. No L3 or workstation candidates.
- Preserve directed transition identity and activity label. Persist `candidate_id` and `ranking_group_id` once per result. Internal group key uses metric, target type, analytical view, full-log scope and qualitative comparability; public `coverage_class` is quantitative. Do not merge restricted/full groups or change exact dense ranks to accommodate DTOs. For public group IDs include full internal identity; if one internal group contains mixed quantitative coverage classes, M1 cannot faithfully describe that group with a single coverage class. Treat as a projection gap requiring review, not silent splitting or re-ranking. Public adapter must validate both group consistency and DTO constraints.
- Use existing seconds, exact score ranking, eligible count, distinct cases, denominator, statistics and actual positive-wait fraction; nulls and reasons when unavailable. Do not equate distinct contributing cases with affected cases. No automatic severity or causal attribution. Resolve all rule/config/view/window references and evidence IDs against stored definitions. Distinguish original evidence capability from execution status. See companion mapping for explicit projection rules.

### KPI starting catalogue (candidate)

`event_count` and `case_count` are safe initial derived counts from the verified canonical population (`unit=count`, `time_semantics=not_applicable`, sample size is canonical event/case count respectively; method describes exact counting, evidence points to committed metadata). All other metrics must use reviewed identifiers, units, scope, denominator and aggregation. For example, an observed case-span statistic is not automatically throughput time of a completed case. Do not average group means without support weighting or recompute metrics in FastAPI. Use derived/observed values only; expose unavailable with null and a reason, never estimated numbers as deterministic KPIs. Exact temporal KPI catalogue and aggregation semantics are review item G-05.

## 8. Errors and trust boundary

The protocol defines `ApplicationError` with stable `ApplicationErrorCode`, safe message and structured details. `diagnostic_code` is internal; M1 `ErrorDetail` only accepts `field` and `issue`, so no silent DTO extension. Preserve useful diagnostic meaning while sanitizing source data and exceptions. HTTP translation is the adapter's responsibility (see mapping). Internal integrity/provider failures are not client validation errors; fail closed. Never accept `ActorContext` as a request-body schema or trust actor kind/role supplied by an AI or client. Authentication is obtained at a trusted server boundary; authorization is performed for every write and read, including evidence. An M2 controlled demo identity provider is not production authentication and must not be exposed as such.

## 9. Contract-first implementation plan

The `AnalysisService` protocol, internal DTO fields and error codes are the starting point for review. It can be imported without Core installed because Core type annotations use `TYPE_CHECKING` and postponed evaluation. This enables API adapter development with test doubles. Real typed fixtures must use the accepted Core candidate, not reimplemented lookalike domain models. Once Core is installed, static checking can resolve the actual types; `typing.get_type_hints` on these DTOs requires resolving the Core symbols explicitly. Do not use runtime annotation introspection to generate public OpenAPI; use the existing `api.schemas` classes. Dataclasses do not perform runtime validation: the real service validates all boundary inputs and persisted objects. A `Protocol` is a structural typing contract, not implementation or security enforcement.

- M2-08: dependency injection of the port; HTTP-to-command and result-to-DTO adapters; fake-based tests of calls, exact IDs, errors and response validation. Do not introduce new public routes until reviewed. Use explicit synthetic fixtures; do not claim fake responses are live analytical outputs.
- M2-07: trusted storage/identity/authorization interfaces; lifecycle transitions; real orchestration and snapshot queries; application tests. Preserve the accepted Core implementation and its original evidence.
- M2-10–12 review: minimized authorized profile access, proposed mapping staging, grounded read-only result/evidence access, explicit human gates; no arbitrary agent approval, data export or execution permission.

## 10. Review gates and acceptance

| ID | Decision needed before freezing v1 | Candidate position |
|---|---|---|
| G-01 | Dataset profiling configuration, scoped attributes | Explicit limited defaults and `scope:name`; review non-default CSV and XES UX |
| G-02 | Mapping document staging/review and grant issuance | Internal typed operations; approve public routes or controlled demo mechanism |
| G-03 | Identity, authorization, revocation, storage/retention | Fail closed; minimal server-side demo provider, no production claim; define access and concurrency policy |
| G-04 | Partial failures and faithful ranking group projection | Preserve statuses/groups; do not silently modify public contracts |
| G-05 | Capability aggregation and KPI catalogue | Agree explicit aggregation truth tables and temporal KPI identifiers; start with counts |
| G-06 | DFG/evidence read route and payload limits | Proposed read-only, exact revision; no raw evidence by default |
| G-07 | Public error statuses/security declarations and versioning | Reconcile with M1; no hidden schema changes |
| G-08 | Integration ownership, PR ordering, AI use and M2 scope | Group agreement, no automatic assignments |

Acceptance candidates (to be exercised in real application/adapter integration, not claimed passed):

| ID | Test | Expected outcome |
|---|---|---|
| AC-01 | Valid CSV and restricted XES registration | Stable source hash; minimized scoped profile; no raw values |
| AC-02 | Empty, oversized, unsupported/malformed source | Structured rejection; no visible valid dataset |
| AC-03 | Wrong dataset hash/format, changed content under same revision | Reject; no approval or execution |
| AC-04 | Invalid V1/V2 mapping; required selector missing; optional selector warning | Blocking errors reject; warnings retained; no auto-confirm |
| AC-05 | AI/service actor or forged human metadata attempts confirmation | Deny; no trusted record |
| AC-06 | Confirmed mapping with absent, forged, revoked or cross-actor grant | Deny before ingestion; no mining/detection calls |
| AC-07 | Valid exact approved/authorized revision | Ingestion once, mining once (shared assessment), detector once; artifact bindings consistent |
| AC-08 | Ingestion fails / fatal storage error | No downstream processing or visible partial success respectively |
| AC-09 | Recognized mining failure in one capability | Preserve independent results; explicit status/limitation, no fabricated data |
| AC-10 | Repeated report/DFG/KPI/finding retrieval | Same analysis/result revision, no re-analysis |
| AC-11 | Cross-analysis evidence ref or unauthorized reader | Deny without revealing foreign data |
| AC-12 | Ranking exact ties, restricted/full groups, zero/unavailable/insufficient support | Preserve Core ranks/status/counts; unsupported public projection fails closed |
| AC-13 | DFG unavailable/failed, L3 reserved | No fabricated graph or L3 finding; explicit limitation |
| AC-14 | HTTP response DTO and errors | Existing M1 regression preserved; agreed extensions independently tested and schema regenerated only after review |
| AC-15 | Integrated workflow without LLM | Manual mapping, confirmation, separate grant, actual deterministic results and authorized retrieval |
| AC-16 | Concurrent/revoked access or partial commit | No unauthorized result/grant reuse; define transaction and recheck policy before claiming concurrency safety |

WP-M2-07.0 can be accepted as a **reviewed design** only after resolving or explicitly deferring these gates with the group. Implementation acceptance, peer review and repository merge are separate. No official files, GitHub issues or decisions have been modified by this draft.
