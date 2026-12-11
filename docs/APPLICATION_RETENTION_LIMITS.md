# WP-M2-07.9c — Bounded Retention and Lifecycle

Status: candidate for Docker acceptance; not a ratified production policy.
The Core and the 14-operation `0.1.0-draft` application port are unchanged.

## Scope and limits

`RetentionLimits` is immutable, positive integer trusted startup configuration.
The demo factory passes the same limits to the repository, identity provider,
ACL and authority. Direct composition must configure each injected provider
explicitly; facade settings apply only to its internally constructed authority.

| Resource | Default |
|---|---:|
| Dataset records | 128 |
| Mapping revisions | 512 |
| Committed analyses | 128 |
| Repository payload bytes | 536870912 (512 MiB) |
| Session references (including revoked tombstones) | 1024 |
| ACL entries | 8192 |
| Approval records | 1024 |
| Confirmed mapping payload bytes | 67108864 (64 MiB) |
| Grant records | 4096 |

Repository accounting includes original source bytes, serialized profile
configuration, proposed mapping bytes and all retained analysis blob bytes.
Confirmed mapping payloads are charged separately to authority. Identical
payloads in distinct logical records are charged separately. Counts include
expired and revoked records. Existing failed attempt history retains its
previous bound of 256 entries. All capacity checks occur under the relevant
existing write lock, before insertion. Idempotent mapping replay and repeated
ACL allow do not consume additional capacity. Denying an ACL entry releases
that entry. Owner ACL capacity is checked before the dataset save; a repository
capacity failure does not add owner permissions.

## Error and lifecycle semantics

Exhaustion raises existing `INTERNAL_ERROR` with a safe constant message and
`RESOURCE_CAPACITY_EXHAUSTED` diagnostic. No raw identifiers, actual quota or
usage are included. This is provisional because the unchanged application
error enum does not contain a capacity code; WP-M2-08 must agree the public
mapping (potentially HTTP 503) rather than expose arbitrary internal details.
No failed analysis is committed on capacity exhaustion. Existing authorized
reads remain available. No eviction, deletion, automatic reference recycling,
or implicit grant issuance is added. A revoked session retains its tombstone
to prevent reprovisioning the same reference. Expired and revoked approvals and
grants retain records. Saturated volatile state requires controlled restart
(with explicit loss of state), not automatic destructive recovery.

## Limitations and follow-up

This is bounded record retention and serialized-payload accounting, not an
RSS limit. Python objects, metadata, temporary buffers, large input/parsed
models, concurrent work, and transport copies are not measured by the byte
counters. Limits are per runtime, not per principal; authorized callers may
exhaust shared capacity. The check on an analysis occurs at publication, after
computation and serialization. Existing source size/profile limits remain.
Benchmarks must measure transient memory, serialization, publication locking
and repeated queries; admission/concurrency limits and per-principal budgets
remain design questions. No durable storage or audit, safe garbage collection,
or distributed quota enforcement is claimed. APP-OBS-07 and APP-REV-03 are
mitigated, not fully resolved. A later cleanup policy requires explicit
reference non-reuse and retention semantics. The original integrity validation
remains in force; these changes do not authenticate stored artifacts against
an attacker controlling the entire repository.

## Verification

20 normative cases: configuration validation, exact record and byte limits,
concurrent repository writes, session tombstones, ACL idempotence/release,
atomic owner provisioning failure, approval and grant saturation, and full
analysis capacity with historical reads. The cumulative Docker gate must
preserve 3338 historical node IDs and add exactly 20 new IDs. 3357 passing
tests and one pre-existing diagnostic deselection are required before install.
