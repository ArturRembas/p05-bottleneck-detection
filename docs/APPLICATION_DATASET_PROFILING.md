# Application Dataset Registration and Profiling — WP-M2-07.4

**Status:** experimental candidate; public application port remains 0.1.0-draft.
No HTTP schema changes, AI mapping, normalization or analytical execution.

## Service boundary

`DatasetService.register_dataset(command, *, context)` and
`get_dataset_profile(dataset, *, context)` match the shared application port.
`register_with_settings(command, *, context, csv_settings=None)` is an
internal candidate extension for testing explicit parser settings. Do not mount
it as a REST endpoint without reviewing G-01 with the API/UI/AI consumers.

Registration requires an authenticated principal with REGISTER_DATASET before
reading the source and again before publication. Source bytes are immutable,
nonempty, bounded by 50 MiB (or a smaller configured bound). The original
SourceReaderRegistry and CSV/XES readers are used, not pandas inference or
automatic delimiter detection. A parse failure or zero observed events
prevents publication; this is a candidate application policy, stricter than
the reader's ability to report an empty structural log. A syntactically valid
one-column CSV is not proof of correct delimiter or valid event semantics.

## Configuration and provenance

The v0.1 default is UTF-8, comma, double quote and required header. Internally,
supported explicit CSV configurations reuse CsvParsingSettings. The canonical
profile configuration bytes use p05:profile-config:v1; the parser receives
settings reconstructed from those bytes. The original source SHA-256 is
independent of the configuration SHA-256. A server-generated opaque dataset ID
and profile ID distinguish each registration. The configuration reference is
`profile-config-sha256:<digest>`; it is not an access token.

CSV attributes preserve header order. XES attributes are the union of keys
attached to observed events, sorted within trace then event scope. Identical
keys in different scopes stay distinct; keys on empty traces or log-level
declarations are not exposed as event selectors. The candidate default maximum
is 512 distinct scoped attributes (server configurable). Existing Core reader
limits still apply. The view contains only structural names, not raw values,
case counts, samples, inferred semantics or complete XES types. Names themselves
may be sensitive; access control is mandatory. The restricted XES reader is not
a full XES implementation.

The repository stores the source bytes and exact profile configuration after
successful parsing. Each new parser configuration requires a fresh registration
and logical identity under this candidate policy, even for identical bytes.
There is no in-place profile update. The helper `require_profile_config` is
intended for WP-M2-07.5: compare the stored profile configuration to the actual
mapping configuration before staging, review and confirmation. It assumes a
validated repository record. Existing lower-level authority methods still
validate mapping semantics against original bytes but do not yet enforce this
new profile-policy guard; they must not be directly exposed as public bypasses.

## Access and failure

No dataset-scoped grants are implicitly issued. The registration response
contains the minimized profile as part of the authorized operation; subsequent
reads require explicit READ_PROFILE on the complete dataset identity. A trusted
administrator can provision narrowly scoped permissions using the existing ACL.
The creator bootstrap workflow and HTTP identity integration remain open G-03
decisions. Until agreed, the full demo workflow requires server-side provisioning.
No grant, confirmation or ingestion is triggered by registration.

Parser failures use sanitized structured SOURCE_PROFILE_INVALID errors (no raw
reader exception or cell values). Unexpected reader exceptions and invalid
provider responses fail closed; detailed safe diagnostic-code projection is a
future adapter decision. Rechecking access before saving and returning reduces
but does not eliminate a concurrent revoke/publication race; no distributed
transaction, durable storage, or quota accounting is claimed.

## Verification

50 added tests cover default and configured CSV, eight supported encoding
spellings, four delimiters, quoting, XES scope collisions, empty traces,
malformed/empty sources, source/config identities, byte/attribute limits,
explicit ACL checks, revocation during profiling and provider failures.
The Protocol and original Core remain unchanged. Candidate local tests are
not a substitute for Docker regression or independent review.
