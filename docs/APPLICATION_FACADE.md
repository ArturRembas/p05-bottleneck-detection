# WP-M2-07.8 — Application facade and integration tests

Candidate implementation; not yet group-approved. No HTTP, AI, Core or protocol changes.

## Composition root

`application.application_service.ApplicationService` structurally implements the
14 synchronous methods of `application_service_protocol.AnalysisService`.
The constructor is a trusted-server-only composition root, not a request DTO.
It constructs one `AuthorizationService` and shares the same injected repository,
identity provider, ACL and reader registry across all internal services as needed.
The same clock is used for authorization and analysis. Server configuration sets
limits, grant TTL and detection policy. No privileged provisioning is exposed
through the facade. All calls forward the exact caller context to the responsible
service; no duplicate analytics, new ranking or exception translation occurs.

```python
from application.application_service import ApplicationService
from application.application_service_protocol import AnalysisService

# repository, identities, policy, source_readers are trusted server dependencies.
service: AnalysisService = ApplicationService(
    repository=repository, identities=identities, policy=policy,
    source_readers=source_readers,
)
```

Keep one instance alive for the lifetime of the volatile runtime. Do not construct
one per request or share one repository across independent authority/locator
instances. The same facade instance must receive submissions, confirmations,
authorizations, analysis creation and result queries. The caller must receive
ActorContext from a trusted identity adapter, not from client-supplied JSON.
ACL provisioning and session lifecycle remain server-side responsibilities.
The facade does not expose administrative approval/grant revocation or nondefault
CSV registration through the unchanged public protocol. Those capabilities need
an explicit trusted integration surface in the later handoff; do not expose
private attributes as HTTP methods. Existing internal providers are unchanged.

## Acceptance

25 integration cases: exact signature parity (14), exact public method set (1),
CSV/XES workflows with all 14 methods (2), and 8 cross-cutting checks covering
explicit ACL provisioning, cross-principal access, forged grants, session
revocation, result/evidence isolation, concurrent runs, same-byte dataset
isolation and upload limits. Query tests prohibit analytical reruns. Tests use
original Core and application modules; Docker acceptance requires real locked
PM4Py. No analytical substitute is included in this package.

Expected collection: 3282 tests, including the existing diagnostic probe.
Expected regression: 3281 passed, 1 deselected, with zero JUnit failures,
errors or skips. Preserve all 3257 historical node IDs and 24 prior files.

## Remaining limitations

Single-process volatile state; no per-request reconstruction or multi-worker
sharing. No production authentication, durable revocation, transaction spanning
ACL verification and publication, public error projection, nondefault CSV API
or automatic permission assignment. APP-OBS-01 through APP-OBS-03 remain open.
The facade is not an API adapter; Python annotations and structural signature
parity are not substitutes for HTTP serialization or full behavioral conformance.
The integration tests use existing trusted test fixtures for provisioning; no
credentials, test identity provider or ACL administration is exposed to clients.
The next increment must address hardening and reproducibility before handoff.
