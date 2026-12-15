# Application Mapping Lifecycle — WP-M2-07.5

**Status:** experimental candidate, not an approved interface revision. The
0.1.0-draft application protocol and accepted Core remain unchanged.

## Operations and boundaries

`MappingService` implements the five existing mapping/authorization methods:
`submit_mapping`, `propose_mapping`, `get_mapping_document`, `confirm_mapping`,
and `request_ingestion_authorization`. It shares the same repository, authority
and reader registry as the dataset service. Bind one long-lived instance per
volatile application runtime; do not instantiate it per HTTP request.

- Submission authenticates and checks SUBMIT_MAPPING before retrieving source
  bytes. V1 validates the mapping and source identity, format and proposed-only
  approval status. The exact parser configuration must match the registered
  profile. Store immutable bytes and the original Core revision fingerprint.
  A different payload at an existing revision is rejected. An identical retry
  by an authorized actor returns the original document reference. Revisions
  are explicit, not automatically selected as latest.
- Proposal and review resolve the dataset ID/document reference through the
  service-local locator, then require READ_MAPPING on the exact dataset
  identity. Resolve the immutable mapping from the repository, verify profile
  configuration and read the actual bytes using the existing CSV/XES reader.
  Run V2 semantic validation; reject blocking diagnostics using structured
  codes and canonical locations; retain non-blocking warnings. Return a fresh
  proposed mapping view; do not normalize or create approval/grant records.
  V2 does not certify individual event values.
- Confirmation requires READ_MAPPING and CONFIRM_MAPPING, and the authority
  enforces a trusted human identity, reparses the source and revalidates V2.
  Check profile configuration again before calling the authority. Its separate
  confirmed snapshot preserves the revision fingerprint. Original proposal
  bytes remain unchanged. A confirmation does not authorize ingestion.
- Grant requests verify the profile/revision and delegate to the authority,
  which enforces AUTHORIZE_INGESTION, EXECUTE_ANALYSIS, the active approval,
  same-human/session policy, expiry and revocation. No caller-supplied approval
  is accepted as evidence. Actual ingestion is a later operation.

## Candidate implementation decisions

| ID | Choice |
|---|---|
| APP-M01 | Staged V1 submission, V2 validation at proposal/review and confirmation |
| APP-M02 | Exact parser/profile binding on submission, review, confirmation and grant |
| APP-M03 | Original Core mapping snapshot and fingerprint; fresh review views |
| APP-M04 | Same immutable revision is idempotent for authorized submitters |
| APP-M05 | Review diagnostics retain V2 warnings; blocking errors reject |
| APP-M06 | Single-instance document locator, not a second content repository |
| APP-M07 | Existing trusted authority performs explicit human confirmation and separate grant |

## Limitations and integration constraints

The existing repository port resolves a document using a full dataset identity,
whereas the public application methods receive only dataset ID and document
reference. This candidate keeps a volatile locator for documents successfully
submitted through this service. The locator does not authorize access, does not
store mapping content, and is not a durable index. A new service instance
cannot recover old locators automatically; an authorized identical resubmission
can restore one. Use one instance per repository until a reviewed repository
lookup/index extension is implemented. Multiple process workers and restart
recovery are not supported. The locator's existence/nonexistence can produce
403 vs 404-like internal codes; public error normalization is a REST review item.

Submission may store a V1-valid but V2-invalid draft. Such a draft is rejected
by proposal/review/confirmation, and is not silently repaired or overwritten.
The confirmation operation expresses a trusted explicit human decision; the
service cannot prove a user visually reviewed a page. An AI can submit/read
only with explicit permissions and cannot confirm or grant. Repeated human
confirmation can create multiple independent active approvals, following the
existing authority; automatic supersession is not implemented.

READ_MAPPING is checked before delegation to confirmation; the authority
rechecks CONFIRM_MAPPING, not READ_MAPPING, during its own commit. Revocation
between checks and writes is not transactional across the policy, repository,
and authority. Do not expose low-level repository or authority operations as
HTTP or agent tools: bypassing this facade would omit the profile guard. The
analysis orchestrator must independently check the profile binding at execution
and recheck authorization before result commit. No production identity provider,
ACL provisioning workflow, persistent audit log, public REST routes, or LLM is
implemented here. V2 reader/validator is assumed trusted. Raw reader diagnostics
and exception text are not returned; the current Core V2 messages are fixed
and their locations are canonical fields. HTTP error projection remains open.

## Verification

The new 47 tests exercise actual CSV and XES mapping-to-ingestion workflows,
explicit parser configuration, immutable revisions, idempotent submissions
(including concurrency), authorized reviews, negative selector diagnostics,
optional selector warnings, source identity mismatch, denied/revoked access,
separate approval/grant lifecycle and V2 versus event-value validation. Test
fixtures do not represent production authorization or industrial data.
