# P05 — Detector Hardening Disposition

**Checkpoint:** WP-M2-06.13c  
**Status:** Candidate engineering disposition; final reproducibility probe pending.

## Verified baseline

The Docker evidence `detection-hardening-06.13a.uI4rKE.log` records 13 new
tests passed, 486 detector tests passed, 2,766 collected, 2,765 conformance
tests passed and one inherited diagnostic deselected. Cumulative detector
coverage: 536 statements, 216 branches, no misses; overall coverage 99%.
The inherited manifest and collection identity were preserved.
All twelve rejection tests passed. The thirteenth test characterizes the
caller-supplied artifact reference, not authentication.

## Corrective implementation (06.13b)

Not required on the evidence of this suite. No application source changes.
Coverage does not prove absence of defects or exhaustive state-space validation.

## Residual limitations and ownership boundary

- The detector consumes a trusted, already verified internal MiningResult.
  Source projection checks do not authenticate its identity or prove that
  upstream objects cannot be tampered with.
- The artifact reference is a nonblank caller-provided identifier.
  Resolution, binding and authorization remain an open WP-M2-07 integration
  responsibility; the exact public artifact lifecycle remains to be agreed.
- HD-09: station-level attribution and denominators remain insufficient;
  implementation deferred in the candidate disposition, subject to group review.
- L3 is reserved/not assessed. No capacity or causal inference is implied.
- HD-06/07: memory, result size and execution cost still require measurement;
  no service-level guarantee is established.
- The 06.12 synthetic signal oracles establish conformance in controlled
  scenarios, not industrial bottleneck detection accuracy.

## Final regression protocol

Run the accepted cumulative suite without modifying application code. Compare
complete JSON payloads in three fresh processes (PYTHONHASHSEED 0, 1, 42):
eight inherited profiles with two policies (16 configurations), and eight
synthetic ground-truth scenarios in two formats with two policies (32).
For each configuration verify round-trip and source immutability, then compare
canonical JSON including provenance and sequence order across the three seeds.
CSV and XES are compared with themselves across seeds, not with one another
as complete payloads. Sorted JSON object keys do not alter sequence order.
A mismatch is an actionable reproducibility finding, not grounds for silently
dropping fields. The recorded SHA-256 values are reproducibility evidence only.
No new pytest node IDs or application files are expected.
