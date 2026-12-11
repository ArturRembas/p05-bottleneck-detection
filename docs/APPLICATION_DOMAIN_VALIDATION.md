# WP-M2-07.1 — Application domain validation (candidate)

Status: experimental implementation against the unchanged 0.1.0-draft
ApplicationService port. Not a ratified contract or a working application service.

## Scope

`application/domain_validation.py` supplies pure checks at the application
boundary. All read/write callers must still use trusted providers and
repository lookups. The module does not authenticate, authorize, issue grants,
confirm mappings, persist artifacts, run analytics or implement any HTTP route.

| Check | Behavior |
|---|---|
| Actor context | Shape and actor-kind validation only; human-kind check is necessary, never sufficient for confirmation |
| Dataset registration | Immutable bytes, explicit Core SourceFormat, nonempty, 50 MiB default limit, SHA-256 from actual bytes |
| Dataset identity | Exact opaque dataset ID, case-insensitive hexadecimal digest comparison; no trimming of identifiers |
| Source integrity | Recompute digest of resolved stored bytes |
| Mapping revision | Exact ID, positive integer version (not bool), supported mapping contract version |
| Proposal snapshot | Core V1 structural revalidation, matching dataset hash and format, proposed status without client approval metadata; canonical immutable bytes and Core versioned fingerprint |
| Command shape | Separate nonblank approval and ingestion grant refs, exact revision structure; refs do not prove authorization |
| Result reference | Nonblank analysis ID, optional nonblank explicit result revision |
| Time | Server-generated aware UTC instants |
| Parser configuration | Reuse Core CsvParsingSettings and supported encodings, deterministic versioned snapshot and digest, no guessing |
| Error details | Existing ApplicationErrorCode with constant sanitized messages, no user values or raw exception messages |

The parser snapshot records normalized Python codec aliases, delimiter,
quotechar and required header. No public API changes. The default initial CSV
profile stays UTF-8/comma/double quote/header as stated in the shared draft.
Nondefault configurations are supported by the internal helper only. A
configuration digest is not a storage reference, a proof of semantic equivalence
of different data, or an authorization credential. G-01 remains open for how
clients choose and revise profiling settings. Ingestion uses the actual mapping
configuration, not a silently substituted default.

Core mapping snapshots deliberately retain the original mapping semantics:
`p05:mapping-revision:v1` excludes approval from its fingerprint. A valid
snapshot does not establish semantic (V2) validity or trusted confirmation.
The later repository must enforce revision collision rules, persistence,
integrity checks and atomic visibility; the authorization provider must bind
approval/grant to the exact stored revision, fingerprint, actor and action.

## Remaining work

- WP-M2-07.2: artifact and revision repository; trusted resolution and immutable
  storage. Result/evidence referential integrity and projection checks require
  committed artifacts and are not implemented here.
- WP-M2-07.3: trusted identity, authorization, approval and grant policy.
- WP-M2-07.4/05: actual profiling, semantic validation and confirmation.
- WP-M2-07.6/07: orchestration, immutable result commits, KPI/DFG/evidence views.
- Public adapter changes, profile settings transport and HTTP/OpenAPI review
  remain separate coordinated work.

## Verification

Run the supplied 80 unit test cases against the accepted Core and then the
combined conformance suite. These tests are structural and integrity checks;
they do not demonstrate real authentication, persistence or end-to-end execution.
Local authoring verification: Python 3.13.5, Pydantic 2.13.5, pytest 9.0.2.
Official candidate acceptance uses the previously accepted immutable Docker
development image (Python 3.14.4). Keep the original three contract files intact.
