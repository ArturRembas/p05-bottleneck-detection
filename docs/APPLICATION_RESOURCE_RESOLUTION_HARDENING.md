# WP-M2-07.9b.1 — Resource resolution hardening

Status: candidate implementation; Docker acceptance and group review pending.

## Disposition

APP-OBS-02 (mapping document and analysis queries): resolve the minimal dataset
identity before loading source bytes, mapping contents or complete result
artifacts. A missing resource and an authenticated caller denied READ_MAPPING
or READ_ANALYSIS return the same respective application error (code, message
and details). Missing/expired authentication and policy-provider failure
remain distinct. READ_EVIDENCE is an additional permission after READ_ANALYSIS;
its denial remains distinct because the analysis is already visible to that
caller. Authorized callers still receive a revision mismatch or artifact
integrity error when appropriate. HTTP error projection must be agreed with
the API owner. This is not a constant-time guarantee and is not a blanket
policy for every command in the application.

APP-OBS-05: remove the service-local document locator. Resolve dataset scope
via the repository and then read the exact mapping document. Multiple service
instances sharing the same repository and trusted identity/ACL dependencies
can read the same drafts. Concurrent identical submissions across instances
resolve to the winning immutable revision. Conflicting revisions are still
rejected. Approval and grant state remains instance-local to AuthorizationService;
a single facade per runtime remains required for full workflow continuity.

Two internal repository methods are added: resolve_dataset_identity and
resolve_analysis_dataset. These return only DatasetIdentity, never raw content.
They are trusted ports, not callable by untrusted clients. Full read still
validates stored bytes and bindings. No public Protocol signature is changed.
The trusted immutable store is assumed to protect scope metadata; this does
not defend against a malicious store that changes all trusted metadata.

## Tests and historical expectations

Existing node IDs are retained. The mapping tests expecting READ_MAPPING
denial now expect MAPPING_DOCUMENT_NOT_FOUND, including revocation detected
after parsing. The old instance-locator test now requires a successful read
without resubmission (historical function name retained). Analysis query tests
expect ANALYSIS_NOT_FOUND for READ_ANALYSIS denial (including final recheck).
The facade cross-principal test uses these revised expectations for reads;
unauthorized execution and explicit evidence permission denial remain unchanged.

14 new normative test cases verify error equality, absence of content loading
before ACL, second-facade mapping reads, cross-instance idempotence, minimal
scope lookup and corrupt artifact handling. Original 07.9a observation probes
are historical evidence, not rerun as acceptance criteria after fixes.

Local application regression: 427 passed using a temporary PM4Py discovery
test double outside the package. Real PM4Py gate required.

## Deferred

APP-OBS-03/04: revocation-to-return/commit windows not eliminated.
APP-OBS-06/08: provisioning and trusted administration are next.
APP-OBS-01/07: authorized queries still reconstruct the entire result;
mapping document lookup still scans stored mappings. No timing-side-channel
guarantee, durable persistence, multi-worker state sharing or production
authentication is introduced. Previous design documents remain historical;
this document supersedes their locator and read-error semantics.
