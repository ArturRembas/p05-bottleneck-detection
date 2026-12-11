# WP-M2-07.9b.3 — Local revocation and publication coordination

Status: candidate implementation; Docker acceptance required. This note supersedes
earlier statements about the uncoordinated *final analysis publication and result
query decision* only. The public 0.1.0-draft protocol and Deterministic Core remain
unchanged.

## Scope and trust boundary

The supported runtime uses the exact InMemoryIdentityProvider,
InMemoryAccessPolicy and InMemoryArtifactRepository implementations, with the
same repository instance wired into AuthorizationService and the consuming
service. Configuration and provider code are trusted. No public admin method
or HTTP route is introduced. Custom providers must supply a separately designed
coordination contract; these final decisions fail closed with
AUTHORIZATION_CHECK_FAILED rather than silently fall back to an uncoordinated
check. Direct private-state modifications, malicious trusted code, distribution,
process crashes and external identity-provider revocation are out of scope.

## Ordering and semantics

The internal coordinated_decision context acquires RLocks in this order:

1. AuthorizationService (approval/grant records);
2. InMemoryIdentityProvider (sessions);
3. InMemoryAccessPolicy (ACL);
4. repository lock when needed by its normal operations.

All three participants stay locked through final authorization and publication.
Existing provider mutation methods synchronize on their respective locks.
Same-thread reentrant mutation/nested decision is rejected rather than relying
on RLock to exclude it. Flags are cleared in finally; locks release on exceptions.
The supported repository does not call authorization code while holding its lock.
Trusted callbacks must not wait for another thread trying to acquire these locks.

Analysis computation and report serialization occur before this boundary.
commit_authorized_analysis checks READ_ANALYSIS and rechecks the exact command,
session, EXECUTE_ANALYSIS, approval and grant. Only then does it invoke the
repository commit, whose existing validation precedes the single publication
assignment. Explicit revocation completed before the decision is observed;
revocation concurrent with the boundary is ordered before the decision or
after publication. It cannot complete between the checks and the commit.
No cancellation of running analytical work is claimed. Session/grant expiry
is evaluated at the authorization checks; elapsed wall time after the last
successful check does not retroactively invalidate the accepted publication.
This is not a guarantee of expiry-at-commit timestamp. No external timestamps
are trusted.

Result queries perform existing minimal scope resolution, authorization,
snapshot load and reconstruction, then coordinate the final READ_ANALYSIS and,
for get_evidence, READ_EVIDENCE checks. The final successful check is the local
read authorization point. A later revocation cannot recall a response already
authorized, including HTTP encoding/transmission after the boundary. Denied
READ_ANALYSIS remains masked as ANALYSIS_NOT_FOUND; READ_EVIDENCE retains its
separate denial after READ_ANALYSIS. Historical reads remain independent of
execution grants, subject to current read permissions.

## Normative regression tests (20 cases)

- Five revocation kinds (session, approval, grant, EXECUTE_ANALYSIS ACL,
  READ_ANALYSIS ACL) completing before publication: reject, no snapshot.
- The same five kinds attempted by a separate thread inside the publication
  boundary: relevant lock held, mutation completes after commit, new execution
  denied.
- Original P07 same-thread callback seam: rejected, no snapshot, guard released.
- Grant revocation during mining: completes without a long-held decision lock,
  later publication denied.
- Grant expiry before final decision: publication denied.
- Three read revocation cases during reconstruction: deny before return.
- Shared final read/evidence decision: concurrent ACL mutation serialized.
- Unknown identity provider at publication and unknown ACL provider at read:
  fail closed.
- Mismatched repository identity: reject boundary.

Thread interleavings use Events and nonblocking lock probes rather than
sleep-based scheduling. Existing historical tests and identifiers are not
changed. The historical 07.9a observation probes remain separate; P07 expected
the old behavior and should not be treated as a normative acceptance test now.

## Remaining limitations and follow-up

APP-OBS-04: local analysis publication/revocation ordering is addressed for the
supported providers, pending Docker verification.
APP-OBS-03: local final result-read authorization is addressed with the explicit
read-decision semantics above; no revocation of already authorized delivery.
This increment does NOT introduce a transaction across mapping submission,
confirmation, grant issuance, dataset registration or HTTP response delivery.
Those operations retain their existing checks and limitations (including
session revocation during owner provisioning). APP-REV-01 remains open.
Repository integrity validation during commit and mapping binding checks occur
inside the coordinated boundary and can be costly; measure lock hold time,
contention and resource consumption in 07.9d. No production SLA or distributed
transaction guarantee. Persistent storage/audit, multiworker operation,
external providers, expiry-at-commit policy and durable cleanup remain open.
