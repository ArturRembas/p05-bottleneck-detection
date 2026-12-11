# P05 — Application Service / FastAPI Mapping

**WP-M2-07.0 ↔ WP-M2-08 · Candidate v0.1.0-draft · 10 December 2026**  
**Status: PROPOSAL — review against M1 commit `42b5c81feb8d480f4ba1346aa2a1431764ea6986`.**

The existing routes and DTOs below were inspected in the captured `api/main.py` and `api/schemas.py` (`detection-dependency-inspection-06.16b.oYUAPu.log`). All business handlers in that baseline are scaffolds returning HTTP 501 after applicable validation. This document proposes wiring them to `AnalysisService`; it does not change `schemas/openapi_v0.2.json` or ratify any extension. All HTTP paths below use prefix `/api/v1` unless specified otherwise.

## 1. Route matrix

| Existing method / path | Actual M1 operation ID | Actual request → response | Application port | Disposition |
|---|---|---|---|---|
| POST `/datasets/upload` | `upload_dataset` | multipart `file` → `DatasetProfile` | `register_dataset` | Implement adapter now |
| POST `/datasets/{dataset_id}/mapping/propose` | `propose_semantic_mapping` | query `mapping_document_ref` → `MappingProposal` | `propose_mapping` | Implement adapter now; draft must already exist |
| POST `/datasets/{dataset_id}/mapping/confirm` | `confirm_semantic_mapping` | `MappingRevision` → `MappingConfirmation` | `confirm_mapping` | Implement adapter now; trusted identity required |
| POST `/analyses` | `create_analysis` | `AnalysisRequest` → `AnalysisResultPayload` | `create_analysis` | Synchronous response; no new job API or policy field |
| GET `/analyses/{analysis_id}/bottlenecks` | `get_candidate_bottlenecks` | path ID → `list[CandidateBottleneck]` | `get_bottlenecks` | Preserve rank, target status and groups; review projection gaps |
| GET `/analyses/{analysis_id}/kpis` | `get_process_kpis` | path ID → `list[ProcessKPI]` | `get_kpis` | Review KPI catalogue |
| GET `/analyses/{analysis_id}/full-report` | `get_full_analysis_report` | path ID → `AnalysisResultPayload` | `get_analysis_report` | Reuse exact same projection as create |
| POST `/analyses/{analysis_id}/countermeasures/approve` | `approve_countermeasure` | `ApprovalRequest` → `ApprovalResponse` | None in v0.1 | Keep disabled pending governed approval |
| POST `/analyses/{analysis_id}/publish` | `publish_analysis_results` | `PublishRequest` → `PublishResponse` | None in v0.1 | Keep disabled; separate consumer-specific published revision interface |
| GET `/analyses/{analysis_id}/export-bpmn` | `export_bpmn_xml` | path ID → XML | None in v0.1 | Keep disabled; no invented BPMN output |
| GET `/health` (no prefix) | `get_health_status` | none → `dict[str, str]` | None | Technical health only; not proof of readiness |

### Internal operations without an M1 endpoint

| Port | Why it is necessary | Candidate HTTP extension (not existing) |
|---|---|---|
| `get_dataset_profile` | Retrieve the same authorized profile | GET `/datasets/{dataset_id}/profile` (exact identity binding) |
| `submit_mapping` | Store an actual TASK-03 proposed document before the reference-based proposal route | POST `/datasets/{dataset_id}/mapping/documents` |
| `get_mapping_document` | Retrieve the exact validated proposal for explicit human review | GET `/datasets/{dataset_id}/mapping/documents/{mapping_document_ref}` |
| `request_ingestion_authorization` | Obtain separate trusted grant after policy evaluation | POST `/datasets/{dataset_id}/ingestion-authorizations` or controlled demo mechanism |
| `get_analysis` | Retrieve metadata only, without re-analysis | GET `/analyses/{analysis_id}` (optional; no async job in v0.1) |
| `get_frequency_dfg` | Reuse actual FrequencyDFG for Streamlit | GET `/analyses/{analysis_id}/dfg` |
| `get_evidence` | Authorized revision-local descriptor retrieval | GET `/analyses/{analysis_id}/evidence/{evidence_id}` |

Do not wire these seven extensions into the published schema until request/response definitions and security requirements are reviewed. In tests, staging/confirmation/grant setup can use controlled trusted providers. For a live vertical slice, at least document submission/review and grant issuance need a reviewed transport or explicitly controlled demo workflow. A fake does not resolve that architectural gap.

## 2. Concrete command translations

The `ActorContext` is always acquired through a trusted dependency; never a request DTO. Exact dataset/hash checks, authorization and reference resolution are performed in M2-07. `SourceFormat` and other Core types are annotated in the protocol, not copied into new public DTOs.

| M1 input | Application representation |
|---|---|
| upload `.csv` / `.xes`, bounded file bytes | `RegisterDatasetCommand(source_bytes=content, source_format=SourceFormat(...))`; verify format/size in service again |
| proposal path ID + query `mapping_document_ref` | `propose_mapping(dataset_id, mapping_document_ref, context=ctx)`; no implicit draft creation |
| `MappingRevision` body | `MappingRevisionIdentity(dataset=DatasetIdentity(dataset_id=..., input_sha256=...), mapping_id=..., mapping_version=..., mapping_contract_version=...)` |
| confirmation path + body | Verify path/body dataset ID equality (`DATASET_ID_MISMATCH`); call `confirm_mapping(revision, context=ctx)` |
| `AnalysisRequest` (inherits `MappingRevision`) | `CreateAnalysisCommand(revision=revision, approval_ref=request.approval_ref, ingestion_authorization_ref=request.ingestion_authorization_ref)` |
| read path analysis ID | `AnalysisRef(analysis_id=analysis_id)`; single committed revision semantics |

The public API may accept some values the Core rejects (strict integers, whitespace-only strings, version/hash constraints, etc.); service validation must not be bypassed. Normalize hexadecimal hash representation only through reviewed Core semantics, never alter source labels. `AnalysisRequest` has no `policy` field, no client timestamp or actor field, and no public result revision input on current GET routes. These omissions are intentional constraints of this draft.

Illustrative route wiring (not a patch):

```python
# In M2-08: get_service and get_trusted_context are server dependencies.
# to_revision, to_public_report and error handling are adapter functions.
@app.post(f"{API_PREFIX}/analyses", response_model=AnalysisResultPayload)
def create_analysis(request: AnalysisRequest,
                    service: Annotated[AnalysisService, Depends(get_service)],
                    ctx: Annotated[ActorContext, Depends(get_trusted_context)]):
    report = service.create_analysis(
        CreateAnalysisCommand(
            revision=to_revision(request),
            approval_ref=request.approval_ref,
            ingestion_authorization_ref=request.ingestion_authorization_ref,
        ), context=ctx,
    )
    return to_public_report(report)
```

This is illustrative synchronous wiring only. Preserve existing route decorators, operation IDs, error schemas and OpenAPI version; do not register duplicate routes. Async uploads may await bounded file reads, then offload synchronous service calls with bounded concurrency. A provider must not place `ActorContext` fields in HTTP request schemas. The `Protocol`/internal dataclasses are not Pydantic response models.

## 3. Response adapters

### Dataset and mapping

| Public field | Source |
|---|---|
| `DatasetProfile.dataset_id`, `input_sha256` | `DatasetProfileView.identity` |
| `format`, `profile_ref` | same named format/ref (convert enum explicitly) |
| `attributes` | scoped names, candidate `scope:name` encoding; profile contains no raw values; review G-01 |
| `MappingRevision` fields on proposal/confirmation | `draft.revision` (flatten dataset identity) |
| `MappingProposal.status`, `mapping_document_ref` | proposed, `draft.mapping_document_ref` |
| `MappingConfirmation.status`, `approval_ref`, `actor_ref`, `confirmed_at` | server-recorded confirmed state, ref, actor and UTC time |

M1 does not expose proposal diagnostics, fingerprint, or complete mapping document; retain these internally, and use the proposed document-retrieval extension for review once agreed. Do not overload `mapping_document_ref` with raw JSON or an approval token.

### AnalysisResultPayload (schema `0.2.0`)

| Public field | Candidate source / rule |
|---|---|
| `analysis_id`, `result_revision`, `timestamp` | `metadata.ref`, server UTC commit timestamp |
| `execution_status` | `completed` for coherent completed snapshot; partial-failure rule pending G-04, see contract §6 |
| `publication_state` | `internal_draft` only |
| `source.format`, `canonical_schema_version`, `source_timestamp_semantics`, `case_notion`, `normalized_timezone`, `source_log_version` | `metadata.source` exact source metadata; omit unknown optional version |
| `source.confirmed_mapping` | Project `metadata.source.confirmed_mapping` to public confirmation; historical approved revision, not a new authorization grant |
| `source.quality_report_ref` | `metadata.artifacts.quality_report_ref` |
| `capabilities` | Evidence eligibility and implementation projection, never just analysis success (see §4) |
| `kpis` | `MetricView` → `ProcessKPI`, `MetricProvenance` from same revision, retain null/reason |
| `candidate_bottlenecks` | actual L1/L2 target assessments via bindings (see §5) |
| `evidence` | `EvidenceDescriptor` → `EvidenceRecord(evidence_id, description, artifact_ref)` |
| `limitations` | explicit limitations from metadata, restricted evidence and failed/skipped outcomes; safe public messages |
| `ai_interpretations`, `simulated_scenarios` | empty collections in deterministic-only path, not generated estimates |

`create_analysis` and `get_full_analysis` share a projection function; `get_bottlenecks`/`get_kpis` return its corresponding collections for the same committed revision. Every metric/finding evidence reference must resolve to a unique evidence record in that revision, and that record's artifact ref must already be bound to the committed report. Preserve actual counts, not counts inferred from a truncated UI list. Internal report projection never sends whole MiningResult or raw canonical events.

## 4. Capability alignment: one-to-one versus aggregation

The Core has 12 capabilities and separate evidence, implementation and execution dimensions. The public `CapabilityAssessment` exposes `status`, `reason`, `runtime_implemented`. It does not expose per-capability execution outcome. Use execution report implementation status (as projected by Core), preserve evidence status and rationale, not `completed` as a synonym for available. A recognized execution failure must be explicit in report limitations and affected KPI availability even if data eligibility was available.

| Public field | Core basis | Candidate mapping |
|---|---|---|
| `process_discovery` | `frequency_dfg`, `process_variants` | aggregate, G-05 |
| `kpi_calculation` | selected reviewed KPI-producing capabilities | aggregate against agreed KPI catalogue, G-05 |
| `bottleneck_detection` | L1 (`inter_event_gaps`), L2 (`queue_waiting_time`) and reserved L3 | aggregate eligible L1/L2 only, disclose L3 not implemented; G-05 |
| `observed_inter_event_gaps` | `inter_event_gaps` | direct |
| `processing_durations` | `processing_duration` | direct |
| `queue_waiting_durations` | `queue_waiting_time` | direct |
| `resource_analysis` | `resource_grouping` | direct **limited to grouping**; no utilization/capacity inference |
| `bpmn_export` | no corresponding implemented Core result | runtime false; do not claim data eligibility beyond established evidence; unavailable with reason pending approved support |
| `simulation` | not run; outside this candidate | runtime false; do not claim data eligibility beyond established evidence; unavailable with reason |

Suggested aggregation rule for review: available only if every capability required by the agreed aggregate scope has available evidence, partial if some evidence is usable but not all required capabilities are fully eligible, unavailable if none has usable evidence; `runtime_implemented` means the agreed aggregate functionality is implemented, independent of evidence, not that every execution succeeded. The exact required capability set and truth table are review blockers for aggregate production adapters. Preserve `reason` for partial/unavailable and limitations for restrictions. Do not silently downgrade evidence availability to unavailable merely due to execution error. `waiting_time_dynamics`, `queue_length`, `resource_utilization`, `capacity_bottleneck_assessment`, repetitions and observed case spans are not separately represented in M1 public capability fields; retain internal outcomes and explicit limitations as applicable.

## 5. Detector and KPI projection details

| Public CandidateBottleneck field(s) | Internal derivation |
|---|---|
| `candidate_id` | persisted binding for evidence category + exact target identity in result revision |
| `target` | L1 `transition`, source_activity = source, target_name = destination; L2 `activity`, target_name = activity; no station ID |
| `evidence_category`, `ranking_status`, `rank` | exact values from target assessment; no recomputation; rank only if ranked |
| `support_policy` | `DetectionResult.policy` exact version and thresholds |
| `observations_count`, `distinct_cases_count` | support eligible count, distinct contributing case count |
| `observation_coverage` | eligible count, denominator, ratio, quantitative coverage class; null ratio for unknown/zero denominator |
| `affected_cases_count`, `case_coverage_ratio` | null unless independently established; not distinct contributing cases; `total_cases_count` may use verified population |
| `primary_metric` | L1 ID `observed_transition_gap`, semantics `observed_inter_event_gap`; L2 `queue_waiting_time`, semantics `queue_waiting_duration`; value exact score mean in seconds, derived status when available, null/unavailable and reason otherwise; sample size equals observations; evidence category matches |
| `median_seconds`, `maximum_seconds` | target statistics when present; otherwise null |
| `positive_wait_fraction` | L2 only, `statistics.positive_fraction` for nonempty evidence; otherwise null |
| `ranking_group` | persisted binding, metric ID, target type, stored view/window refs and **quantitative** coverage class; group is nullable for unranked targets |
| `analytical_view_ref`, `observation_window_ref`, `detector_rule_ref`, `detector_config_ref` | stored exact definitions in `AnalysisMetadata` |
| `severity`, `review_status` | null severity, pending review; do not infer severity or approval from rank |
| `limitations`, `evidence_refs`, `primary_metric.provenance` | source/target limitations, actual method, algorithm version, safe evidence descriptors in same revision; include isolated-positive-wait caveat when applicable |

Check for group semantic incompatibility before constructing public DTOs. Internal grouping includes qualitative comparability; numerical coverage can differ within a restricted group. When all members share one coverage class, separate persisted group IDs and explicit limitations can preserve restricted vs full groups without changing rank. If a group has mixed coverage classes, return a controlled projection error until the group approves a compatible schema extension or revised semantics. Never quietly split a group while leaving ranks that refer to a different population. Preserve exact ties; display floats are not ranking keys. M1 validation requires a ranked positive mean, support thresholds, correct view/metric/coverage, distinct cases <= observations, and a positive-wait fraction for nonempty L2. Do not fabricate values to satisfy validators.

KPI adapter uses the internal `MetricView` fields and converts evidence IDs to `MetricProvenance.evidence_refs`. Public status vocabulary includes `estimated` but deterministic path forbids it. Initial count catalogue proposed in contract §7; additional temporal identifiers/aggregation require review. In particular, observed case span is not automatically throughput duration; do not relabel observed gaps as queue waits. No public `ProcessKPI` field should be derived from LLM output.

## 6. Error mapping (candidate, not current OpenAPI extension)

| ApplicationErrorCode | HTTP candidate | M1 consideration |
|---|---:|---|
| `AUTHENTICATION_REQUIRED` | 401 | security scheme and 401 response not yet declared |
| `AUTHORIZATION_DENIED`, `INGESTION_NOT_AUTHORIZED` | 403 | 403 not yet declared; consider consistent 404 for unauthorized object lookup to prevent enumeration |
| `AUTHORIZATION_CHECK_FAILED` | 500 | fail closed; sanitized provider failure |
| `DATASET_NOT_FOUND`, `MAPPING_DOCUMENT_NOT_FOUND`, `MAPPING_REVISION_NOT_FOUND` | 404 | mapping routes do not yet declare 404 |
| `ANALYSIS_NOT_FOUND`, `EVIDENCE_NOT_FOUND` | 404 | analysis retrieval declares 404; evidence route not yet present |
| `DATASET_ID_MISMATCH`, `MAPPING_REVISION_MISMATCH`, `MAPPING_NOT_CONFIRMED`, `APPROVAL_INVALID`, `RESULT_REVISION_MISMATCH`, `ANALYSIS_NOT_READY` | 409 | confirm/create declare 409; GET routes do not; reconcile response declarations |
| `FILE_TOO_LARGE` | 413 | upload declares 413 |
| `UNSUPPORTED_LOG_FORMAT` | 415 | upload declares 415 |
| `EMPTY_FILE`, `SOURCE_PROFILE_INVALID`, `INVALID_MAPPING`, `INVALID_SOURCE` | 422 | structured validation diagnostics; not a substitute for auth denial |
| `ARTIFACT_INTEGRITY_ERROR`, `PUBLIC_PROJECTION_UNSUPPORTED`, `INTERNAL_ERROR` | 500 | never expose private paths, raw data or exception text; document route-specific 500 gaps |
| `SERVICE_NOT_IMPLEMENTED` | 501 | preserve scaffold behavior until connected |

Existing API `ErrorResponse` has `code`, `message`, `details: list[ErrorDetail]`; each detail has `field` and `issue`. The adapter translates safe diagnostic details without adding an undocumented field. Preserve existing `VALIDATION_ERROR` on FastAPI request-validation failures. Endpoint-specific existing codes for unimplemented services may remain until replaced by implementation. Authentication, authorization, revision mismatch and public projection errors are new behaviors to review; actual OpenAPI schema and security declarations must be updated together after approval. No generic fallback to success or raw unhandled exceptions.

## 7. Immediate M2-08 work and review checklist

| Can implement against fake now | Must await shared decision or real service |
|---|---|
| Inject `AnalysisService` via server-side dependency; adapt public requests into typed commands | Production identity and storage, authorization lifecycle |
| Verify exact route invocation and ID/hash/revision propagation | Actual draft staging and grant issuance transport |
| Verify existing M1 DTOs and shared response projection with reviewed synthetic fixtures | Partial failure and aggregate capability truth tables |
| Map known HTTP errors, test proposed errors separately | OpenAPI security/response changes and external consumer review |
| Test DFG view using actual `FrequencyDFG` fixture from accepted Core candidate | DFG HTTP DTO/route and evidence exposure limits |
| Preserve existing 103 API tests until intentionally updating scaffold expectations | Replace 501 expectations with real-service integration cases when connected |

Review priority: G-01/G-02/G-03 (make a real authorized workflow possible), G-04/G-05 (make result projections faithful), G-06/G-07 (agree public routes and security/error contracts). The AI layer must also review scoped profiles, exact mapping revisions and evidence references. Do not change the official repository or assign work without group agreement.
