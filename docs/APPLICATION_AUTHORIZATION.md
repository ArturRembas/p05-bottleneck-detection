# WP-M2-07.3 — Trusted identity and ingestion authorization

**Status:** experimental candidate, not an approved security policy. This increment preserves the shared Application Service Protocol 0.1.0-draft and the original Core provider interfaces.

## Boundary and responsibility

`AuthorizationService` depends on `ArtifactRepository`, `IdentityProvider`, `AccessPolicy`, `SourceReaderRegistry` and a trusted UTC clock. `ActorContext` must be constructed by a trusted server adapter after authentication. It is not a credential: a client must never supply a context, authentication reference, actor kind, ACL, session, provider or trusted approval record as proof of identity. The in-memory identity provider resolves explicitly provisioned sessions; it does not verify passwords, tokens or identity-provider signatures. Administrative provision/allow/deny/revoke functions are exclusively internal bootstrap or test operations, not public endpoints.

The candidate ACL is deny by default, keyed by actor reference, actor kind, action, logical dataset ID and actual SHA-256. Registration permission is separately global, without granting access to a newly registered dataset automatically. Dataset registration and owner-policy provisioning must be coordinated in WP-M2-07.4; there is no implicit ownership. Read-profile, submit/read-mapping, confirm, grant, execute, read-analysis and read-evidence are distinct actions. Future query services must resolve the actual result revision and its dataset binding before applying authorization; an arbitrary dataset ID from a caller must not stand in for that binding. Dataset-level ACLs do not implement finer per-result or per-evidence ownership rules. Public error masking is an adapter responsibility.

## Confirmation and grant lifecycle

1. Authenticate and authorize confirmation against the exact dataset. Only an authenticated human is eligible even when an ACL is misconfigured.
2. Resolve the immutable stored proposal and actual source. Use the existing Core reader with the mapping's own CSV settings where applicable, then call `validate_mapping_semantics` (V2). Reject unreadable or semantically invalid sources. This recheck is not proof of all per-event value validity or proof that the human interpreted the dataset correctly. Full normalization is separate. The future proposal/review interface must retain warnings and display the exact reviewed revision and fingerprint.
3. Create a separate `TrustedApprovalRecord` and confirmed mapping snapshot with server-generated approval reference, actor and timestamp. Use the original Core serialization and fingerprint functions. Confirmation must preserve the proposed mapping's semantic fingerprint; the stored proposal is not overwritten. Repeated explicit confirmations produce distinct records, not automatic supersession.
4. A separate human grant operation checks an active approval, exact revision, current grant and execution permissions. The initial candidate policy permits the same human principal to confirm and authorize ingestion; grants are bound to the executing actor and current session. No implicit cross-actor or agent delegation. A grant has a distinct server-generated reference and an expiry bounded by the current session and configured TTL (default 15 minutes; positive and at most 24 hours). It is reusable within the same active session for the same approved operation/revision until expiration or revocation; no implicit authorization for another dataset, session, actor, revision or action. This reuse policy is a proposal, not a ratified project decision.
5. `prepare_ingestion()` resolves actual bytes and confirmed snapshot, and creates a request-scoped `IngestionBinding` implementing `ApprovalReader.get_approval` and `IngestionAuthorizer.is_authorized`. The binding rechecks current execution permission, session, grant and approval at each Core provider call. The Core request's fields must match the independent trusted grant exactly. Unknown/invalid references and non-boolean policy answers deny access. Provider errors are sanitized; the Core handles provider exceptions fail-closed. Core still validates source bytes and full mapping fingerprint independently.
6. Revocation of an approval invalidates dependent grants at subsequent checks. Grant/session revocation and execution ACL removal also deny future use. Removing confirmation or issuance permission alone is not retroactive revocation of existing approvals/grants; explicitly revoke those records when intended. The service has an explicit `recheck_execution` admission check for future use immediately before result commit.

## Integration sketch (trusted internal wiring only)

```python
binding = authority.prepare_ingestion(command, context=trusted_context)
service = IngestionService(
    approval_reader=binding,
    authorizer=binding,
    source_readers=readers,
)
ingestion = service.ingest(
    binding.source_bytes,
    binding.confirmed_mapping(),
    authorization_ref=command.ingestion_authorization_ref,
    quality_report_ref=server_allocated_quality_ref,
)
# Check ingestion outcome before mining. Recheck before publication/commit.
```

This increment does not implement full analysis or public transport. The composition root must own provider instances and make the explicit human confirmation action meaningful. No automatic confirmation on mapping generation or grant issuance as a side effect of confirmation.

## Limitations and future gates

- Volatile process-local records and ACL; no production authentication, durable audit, retention, shared-worker persistence, or administrator API.
- RLock serializes local approval and grant record operations; identity and ACL providers have separate locks. Checks are current at their evaluation points; revocation concurrent with execution after the last check may race. No claim of atomic revocation with ingestion/commit, interruption of in-flight execution, or distributed transaction safety. WP-M2-07.6/07.9 must address the policy for publication and the remaining race, and explicitly document the limitation if a controlled single-process prototype is retained.
- No delegated agent execution, cross-user grant transfer, grant consumption counter, automatic supersession, token issuance, or identity proof from arbitrary request data. Decide G-03 and grant policy before public integration.
- V2 validation is source-wide selector/rule compatibility, not event-level validity; UI warnings and human review workflow belong to WP-M2-07.5.
- Confirmed snapshots and grants are stored in the authority, not the public artifact repository. Both must have a consistent lifetime in the eventual persistent implementation.
- Exact actor/session checks do not protect a compromised trusted adapter or a caller with direct Python access to internal state.
- Authorization of committed results/evidence, ownership provisioning, failure audit and orchestrator integration are not yet implemented.

## Verification

The candidate tests exercise original CSV ingestion (not a mock analytical pipeline), mapping V2 rejection, independent approval/grant records, exact Core request binding, same-byte/different-dataset isolation, cross-actor/session/revision rejection, expiry, revocation after prepare, provider failures, and concurrent confirmation reference uniqueness. Prior domain and repository tests remain unchanged. XES-specific lifecycle validation, full analysis and HTTP authentication require later integration tests.
