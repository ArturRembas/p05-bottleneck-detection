# WP-M2-07.9b.2 — Controlled provisioning and administration

Status: candidate for isolated M2 acceptance; not a ratified production policy.

## Scope and trust boundary

The existing `AnalysisService` protocol and its 14 signatures are unchanged.
`ApplicationService(..., owner_provisioning=False)` retains the previous explicit
ACL semantics. `create_demo_runtime` is a server-side composition function for
one volatile process. It creates a new repository, identity provider and ACL,
with no initial identities or permissions. Set `owner_provisioning=True`
explicitly to enable the proposed human owner workflow. Only the exact supported
in-memory provider types are accepted for that mode; it is not a generic
transactional persistence contract.

The runtime has three capabilities:

- `service`: the unchanged `AnalysisService` port.
- `configured_registration`: only `register_with_settings`, using the same
  dataset service, limits, authorization, provisioning and repository. It is a
  narrow internal transport adapter for G-01, not a new public REST operation.
- `administration`: trusted bootstrap and policy maintenance (provision/revoke
  session, allow/deny exact scoped permissions, revoke approval/grant). This is a
  privileged object capability, **not** an authenticated administrative endpoint.
  Never serialize it, accept it from a client, expose it as an AI tool, or mount
  its methods as public HTTP routes. It must remain in trusted composition code.

A session reference is not an HTTP credential. Transport authentication must
independently resolve identity and construct ActorContext. Startup/bootstrap must
not derive registration or administration privileges from arbitrary request data.

## Candidate owner policy

An active authenticated human with the independent REGISTER_DATASET permission
may register a source. The policy grants exactly READ_PROFILE, SUBMIT_MAPPING,
READ_MAPPING, CONFIRM_MAPPING, AUTHORIZE_INGESTION, EXECUTE_ANALYSIS,
READ_ANALYSIS, READ_EVIDENCE for the new logical dataset ID plus source SHA-256.
No global permissions, wildcard, other dataset ACL, session creation, approval,
ingestion grant or delegation is produced. Future Action members are not included
by default. Nonhuman registration is denied in owner mode before parsing, even if
REGISTER_DATASET was assigned. The legacy mode does not change. Explicitly
assigned nonhuman permissions remain subject to the original human-only checks.

The new owner permission set belongs to the principal (actor_ref, actor_kind),
not just the creating session. Every later operation still authenticates an
active session and checks its ACL. An administrator may revoke individual ACLs.
A separate approval and a separate session-bound grant remain mandatory.

## Publication and failure behavior

Registration performs the original pre/post-parse admission checks. In owner
mode the concrete ACL serializes the final registration-permission check,
construction of the new permission set and repository save under its RLock.
The repository refuses duplicate dataset/profile IDs, even for equal bytes.
The ACL update is prepared before the save and published only after it succeeds.
Ordinary pre-save failures and identity collisions add no owner permissions.
Authorized API access checks using this ACL cannot observe a partly provisioned
permission set. This is not a general atomic transaction spanning identity,
repository and authority providers; raw trusted repository inspection is outside
that visibility guarantee. A session can still be revoked after its final check.
Interruption, process failure, external providers and multi-worker state are not
covered. Copying the ACL set and holding its lock across repository validation
have a cost to measure in WP-M2-07.9d. No new locks are held during mining.

## Server-side composition example (synthetic demo only)

```python
from datetime import datetime, timedelta, timezone
from application.application_service import create_demo_runtime
from application.authorization import Action, Session
from application.application_service_protocol import ActorContext
from core.ingestion.source_reader import SourceReaderRegistry
from core.ingestion.csv_reader import CsvReader
from core.ingestion.xes_reader import XesReader
from core.models.common import SourceFormat

runtime = create_demo_runtime(source_readers=SourceReaderRegistry({
    SourceFormat.CSV: CsvReader(), SourceFormat.XES: XesReader(),
}), owner_provisioning=True)
# Trusted bootstrap example, not a login endpoint or a credential:
runtime.administration.provision_session(Session(
    actor_ref="demo-human", actor_kind="human",
    authentication_ref="server-resolved-demo-session",
    expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
runtime.administration.allow("demo-human", "human", Action.REGISTER_DATASET, None)
# In real handlers obtain context from trusted authentication. Do not copy this
# constant example into a production handler or accept it from request JSON.
service = runtime.service
configured_registration = runtime.configured_registration
```

Keep one runtime for the application lifespan. Pass only the service port and,
where required, the configured registration capability to transport adapters.
Admin allowance for a dataset verifies its exact stored identity; human-only
permissions cannot be assigned to nonhumans via this administrative interface.
Admin revocation delegates to the original trusted providers. No automatic
revocation on grant expiry or durable audit is added in this checkpoint.

## Verification

22 new normative tests: unchanged public port; default-deny mode; bootstrap
without privileges; nonhuman rejection; full CSV and XES workflows without
manual per-dataset ACL provisioning; exact owner permissions; isolation and
explicit narrow delegation; nondefault parser configuration; rejected input;
repository rejection and ID collisions; final registration ACL recheck;
concurrent registrations; admin ACL scope; approval, grant and session revocation;
independent runtimes. Full regression preserves prior node IDs. Local preparation
uses a temporary discovery test double for PM4Py; the host acceptance gate
requires the real pinned PM4Py and does not include that double.

## Open issues

APP-OBS-06/08: candidate solution for the volatile demonstration; requires Docker
acceptance and group agreement. No change to public OpenAPI; configured CSV
transport and HTTP identity adapter require WP-M2-08 coordination. APP-OBS-03/04:
revocation/publication ordering is still open; the next checkpoint must define
and verify the linearization boundary for supported providers. APP-OBS-07/09 and
APP-REV-03: resource limits, cleanup, persistence and audit remain open. No
production security certification or general distributed transaction is claimed.
