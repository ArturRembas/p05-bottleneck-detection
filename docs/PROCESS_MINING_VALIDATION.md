# P05 — Process Mining and Performance Analysis Validation

**Work package:** WP-M2-05 · **Status:** experimentally validated candidate, pending peer review and integration.

## 1. Scope and provenance

This report documents the isolated M2 candidate developed under Issue #22, following the WP-M2-04 baseline. It is not a declaration of milestone completion, merge approval, production readiness, or causal bottleneck identification. The detector itself belongs to WP-M2-06. The experimental work package identifiers and benchmark settings are local engineering choices, not additional course requirements.

The core consumes an authorized ingestion result, assesses data quality and capabilities, prepares canonical-event and resolved-occurrence contexts, executes registered algorithms, verifies analytical evidence against the prepared source, and validates the integrated MiningResult. Expected analytical failures are isolated in typed outcomes; unexpected failures are not silently converted to successful results.

| Implemented capability | View and interpretation |
|---|---|
| Frequency DFG | Directed adjacency of canonical observations; not necessarily productive-activity transitions. |
| Process variants | Observed sequences of canonical activity labels per case. |
| Observed repetitions | Repeated labels within cases; not automatically rework. |
| Inter-event gaps | Differences between adjacent observation timestamps; not automatically waiting times. |
| Observed case spans | Last minus first observed timestamp; not necessarily complete business throughput time. |
| Processing duration | Resolved start-to-completion intervals when admissible. |
| Queue waiting time | Resolved queue-entry-to-start intervals when admissible. |
| Resource grouping | Observation counts by supported resource identifier; not utilization or capacity. |

The four explicitly unimplemented capabilities are queue length, resource utilization, waiting-time dynamics and capacity bottleneck assessment. The integrated inventory has 12 outcomes. A completed outcome may carry unavailable evidence rather than a numeric estimate. Unknown denominators remain unknown; missing observations are not replaced with zero. Independently valid zero-length intervals are retained.

## 2. Functional verification

| Indicator | Final observed value |
|---|---:|
| Inherited conformance tests | 1,463 |
| New WP-M2-05 conformance tests | 816 |
| Total conformance tests | 2,279 passed |
| Separate diagnostic pytest probe | 1 |
| Unique collected node IDs | 2,280 |
| Duplicate module-level test/helper function definitions | 0 |
| Statements / uncovered | 3,522 / 6 |
| Branches / partially covered | 1,488 / 6 |
| Reported combined coverage | 99% |
| `core/mining/` coverage | 100% |
| Final regression time | 5.85 s |

Collection fingerprint (SHA-256 of sorted node IDs, newline-terminated):

```text
9085a92abdfbb3c3e56618dec4f13392c84bff79fea1d9fa9704689cef7d4325
```

Six paired CSV/XES acceptance profiles were tested against independently specified numerical oracles: completion-only, inline, partial inline, zero waiting, correlated lifecycle and invalid redundant lifecycle endpoint. All 18 acceptance tests passed. Analytical equivalence preserves format-specific provenance rather than requiring identical complete payloads across source formats.

Ten complete baseline fingerprints and 120 outcome fingerprints remained identical across the local-support refactoring and hash seeds 0 and 1. The temporal limitation diagnostic experiment rejected all 11 inconsistent inventories while preserving three valid baseline outputs. Twelve local-support mutation tests verified rejection and failure isolation. An AST audit removed 55 shadowed definitions across 23 groups without changing the collected node-ID inventory. The static duplicate guard remains scoped to module-level function definitions.

`mining_result.py` has a documented defensive branch at line 558 not reached under the validated population invariants. The remaining uncovered statements/branches are inherited from earlier work packages. Coverage is evidence of exercised code, not a proof of semantic correctness.

## 3. Experimental protocol

Host: AMD Ryzen 7 8700G, 8 physical cores / 16 logical threads, 59 GiB reported RAM, Linux 7.0.0-44-generic, Docker 29.8.0. Candidate environment: Linux amd64, Python 3.14.4, pandas 2.3.3, PM4Py 2.7.23.11, Pydantic 2.14.4, pytest 9.2.0.

Image ID: `sha256:141850ff8fd2fe42c2af4893902e23c86b1b3a7100f25d6da057fdc5eb9af457`.

Each worker ran sequentially in a fresh Python process, with networking disabled, hash seed 0, and OMP/OpenBLAS/MKL thread settings of 1. The main and instrumented experiments used an 8 GiB container memory limit, no swap, and a 300 s per-worker timeout. The smoke experiment had no explicit memory limit. The main experiment randomized configuration order within each size and repetition with a deterministic seed.

| Experiment | Matrix | Workers |
|---|---|---:|
| Smoke | 3 profiles × 2 formats × 300 events × 2 repetitions | 12 |
| Main | 3 profiles × 2 formats × 4 sizes × 5 repetitions | 120 |
| Instrumented | 6 configurations at 300 events × 1; 6 at 12,000 × 3 | 24 |
| Total | Separate from pytest | 156 |

P1 uses completion-only observations, P2 uses inline temporal endpoints, P3 uses three correlated lifecycle observations per occurrence. P1/P2 have 10 events per case; P3 has 30 observations (10 occurrences) per case. Thus equal event counts do not imply equal productive occurrence populations. The benchmark scales mainly by increasing the number of cases.

End-to-end timing includes ingestion and the integrated mining service. It excludes data generation, mapping/service construction, module imports, JSON serialization, round-trip validation and fingerprinting. Peak RSS is a process high-water mark, not a phase allocation. It includes setup and, at the final checkpoint, round-trip validation and fingerprinting. No API transport, concurrent requests, AI inference or detector computation are measured.

## 4. Main benchmark results

All 120 workers completed; 24/24 configurations were reproducible, 12/12 matched-format analytical payloads were equivalent, and the original smoke fingerprints were preserved (as reported by the acceptance log). Values below were recalculated from the raw records. Five repetitions per configuration support descriptive statistics, not strong tail-latency estimates.

| Profile | Format | Events | Median E2E (s) | Min–max (s) | IQR (s) | Events/s | JSON (MiB) | Final peak RSS (MiB) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| P1 | CSV | 300 | 0.039 | 0.036–0.040 | 0.002 | 7783 | 0.10 | 193.30 |
| P1 | CSV | 3,000 | 0.302 | 0.299–0.333 | 0.005 | 9930 | 0.75 | 240.69 |
| P1 | CSV | 12,000 | 1.202 | 1.191–1.239 | 0.009 | 9986 | 2.92 | 396.73 |
| P1 | CSV | 30,000 | 3.303 | 3.184–3.380 | 0.060 | 9083 | 7.31 | 709.24 |
| P1 | XES | 300 | 0.039 | 0.038–0.042 | 0.001 | 7696 | 0.10 | 193.45 |
| P1 | XES | 3,000 | 0.312 | 0.308–0.371 | 0.046 | 9611 | 0.75 | 240.65 |
| P1 | XES | 12,000 | 1.344 | 1.335–1.386 | 0.035 | 8931 | 2.92 | 397.26 |
| P1 | XES | 30,000 | 3.551 | 3.402–3.946 | 0.040 | 8448 | 7.31 | 710.58 |
| P2 | CSV | 300 | 0.072 | 0.071–0.073 | 0.001 | 4145 | 0.45 | 218.71 |
| P2 | CSV | 3,000 | 0.678 | 0.660–0.775 | 0.099 | 4422 | 4.28 | 496.07 |
| P2 | CSV | 12,000 | 2.972 | 2.942–3.044 | 0.068 | 4038 | 17.07 | 1418.29 |
| P2 | CSV | 30,000 | 8.674 | 7.926–9.134 | 0.535 | 3459 | 42.81 | 3263.62 |
| P2 | XES | 300 | 0.076 | 0.075–0.085 | 0.003 | 3939 | 0.45 | 219.14 |
| P2 | XES | 3,000 | 0.717 | 0.708–0.844 | 0.007 | 4186 | 4.28 | 496.46 |
| P2 | XES | 12,000 | 3.194 | 3.155–3.359 | 0.033 | 3757 | 17.07 | 1420.06 |
| P2 | XES | 30,000 | 8.746 | 8.432–9.252 | 0.435 | 3430 | 42.81 | 3268.58 |
| P3 | CSV | 300 | 0.047 | 0.045–0.049 | 0.002 | 6375 | 0.23 | 199.91 |
| P3 | CSV | 3,000 | 0.384 | 0.372–0.435 | 0.035 | 7810 | 1.96 | 298.29 |
| P3 | CSV | 12,000 | 1.653 | 1.623–1.681 | 0.004 | 7261 | 7.79 | 626.88 |
| P3 | CSV | 30,000 | 4.361 | 4.221–4.476 | 0.065 | 6878 | 19.54 | 1284.06 |
| P3 | XES | 300 | 0.048 | 0.047–0.051 | 0.001 | 6220 | 0.23 | 199.90 |
| P3 | XES | 3,000 | 0.403 | 0.397–0.463 | 0.007 | 7436 | 1.96 | 298.58 |
| P3 | XES | 12,000 | 1.790 | 1.767–1.814 | 0.023 | 6702 | 7.79 | 628.69 |
| P3 | XES | 30,000 | 4.806 | 4.644–5.099 | 0.180 | 6242 | 19.54 | 1288.34 |

### 4.1 Scaling and serialization

At 30,000 observations, end-to-end medians range from 3.303 to 8.746 s; the maximum individual observation is 9.252 s. Empirical adjacent scaling exponents between 12,000 and 30,000 range from 1.059 to 1.169. This indicates modest superlinear growth over the last measured interval, not a formal asymptotic complexity bound.

| Profile | Format | Peak through mining (MiB) | Final peak (MiB) | Serialization median (s) | JSON validation median (s) | Median E2E + serialization + validation (s)* | Bytes/event | Expansion |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| P1 | CSV | 395.64 | 709.24 | 0.056 | 0.643 | 4.015 | 255.4 | 6.68× |
| P1 | XES | 396.96 | 710.58 | 0.054 | 0.701 | 4.296 | 255.4 | 2.21× |
| P2 | CSV | 772.42 | 3263.62 | 0.521 | 5.342 | 14.636 | 1496.4 | 15.72× |
| P2 | XES | 777.14 | 3268.58 | 0.804 | 5.219 | 14.961 | 1496.4 | 4.59× |
| P3 | CSV | 456.54 | 1284.06 | 0.308 | 2.346 | 7.052 | 683.1 | 10.98× |
| P3 | XES | 465.24 | 1288.34 | 0.228 | 2.382 | 7.381 | 683.1 | 2.72× |

*Median of per-run sums of the three measured intervals, not a separately measured end-to-end API latency.

P2 XES reaches 42.81 MiB of serialized results and 3.19 GiB final peak RSS at 30,000 observations, while peak RSS through mining is 777.14 MiB. This difference is associated with later worker operations, including serialization, round-trip validation and fingerprinting; the experiment does not isolate individual allocation causes. In P2, two admissible interval inventories per observation contribute to larger results. A lower expansion factor for XES does not imply a smaller analytical output.

## 5. Instrumented phase decomposition

All 24 instrumented workers preserved source and result fingerprints, analytical payload fingerprints, output size and metric supports relative to the main benchmark. Each of the 22 measured phases was invoked once per worker. Phase medians and median shares are computed separately from per-worker observations and need not add exactly to the total.

At 12,000 observations, the following median shares of the mining service were measured:

| Profile | Format | Quality | Context | Index | Algorithms | Source verification | Integrated validation | Residual |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| P1 | CSV | 40.38% | 9.15% | 0.55% | 25.13% | 17.24% | 4.76% | 2.49% |
| P1 | XES | 39.12% | 9.37% | 0.36% | 24.29% | 21.02% | 4.41% | 1.89% |
| P2 | CSV | 22.82% | 5.00% | 0.14% | 26.58% | 36.17% | 6.97% | 1.44% |
| P2 | XES | 23.17% | 5.48% | 0.22% | 26.01% | 36.65% | 6.70% | 1.40% |
| P3 | CSV | 20.59% | 6.01% | 0.23% | 25.98% | 34.22% | 10.28% | 2.28% |
| P3 | XES | 24.33% | 7.16% | 0.25% | 24.25% | 31.84% | 9.95% | 2.18% |

Source verification is the largest measured category for P2 and P3 at 12,000 observations. In P2 it accounts for approximately 36–37% of mining-service time; processing-duration and queue-waiting verification are the two largest individual verification phases. P1 is dominated by quality assessment (approximately 39–40%). The combined verification-index, source-verification and integrated-model-validation median share is approximately 22.6–25.9% in P1, 44.0–44.2% in P2 and 42.5–44.7% in P3. These categories provide defensive checks and should not be removed merely to improve timing.

The measured instrumented/non-instrumented median timing ratios at 12,000 observations lie between 1.038 and 1.086. They combine instrumentation overhead and run-to-run variability and are not an isolated overhead measurement.

## 6. Hardening disposition and limitations

| ID | Disposition |
|---|---|
| HD-01, HD-03, HD-04 | Temporal context and structured limitation integrity verified in exercised scenarios. |
| HD-02 | Integrated-result defensive branch redundancy documented under validated invariants. |
| HD-05 | CSV/XES equivalence verified for acceptance profiles and scaled benchmark profiles. |
| HD-06, HD-07 | Computational cost, memory and serialization size characterized in measured range; no production capacity claim. |
| HD-08 | Open trust-boundary limitation; internal objects are not authentication tokens. |
| HD-09 | Activity/station L2 aggregation scope deferred to detector design. |
| HD-10, HD-11 | Source consistency and analytical failure isolation verified in exercised scenarios. |
| HD-12 | Duplicate module-level function definitions corrected and guard verified. |
| HD-13, HD-14 | Source verifier coverage and occurrence-local qualitative support integrity verified in exercised scenarios. |

The separate correlation-context probe changes occurrence association from three ambiguous groups (zero admissible intervals, unknown denominator) to one admissible group while keeping the declared canonical-log and mapping-revision fingerprints unchanged. This demonstrates that internal consistency is not authentication. Future application/API boundaries must bind authorized revision metadata, canonical observations and diagnostics, and must not accept arbitrary client-supplied prepared contexts. No externally exploitable API vulnerability was demonstrated.

Shared qualitative policies reduce inconsistent implementations but are not independent semantic oracles. Synthetic datasets do not represent every manufacturing workload. Long traces, larger activity/resource cardinalities, concurrent workloads, malicious or extreme input sizes, different hosts and the full P05 system are outside the measured performance envelope. PM4Py's environment metadata reports AGPL-3.0-or-later; distribution and license compatibility require separate review.

## 7. Recommended integration direction (proposals)

Proceed to detector implementation using verified typed results and explicit coverage/limitations. Do not equate long observed gaps with queue waiting, repeated activity labels with rework, or resource frequencies with utilization. Capacity bottleneck assessment remains unimplemented; any ranking must be evidence-aware and must abstain where required evidence is absent.

Retain full internal evidence for traceability. Consider a compact external summary with authorized references to complete evidence, selective serialization, explicit resource limits, and profiling before optimization. Do not bypass validation across trust boundaries. No new performance SLA or API contract is approved by this report.

## 8. Reproduction and evidence inventory

Use the immutable image with the candidate source tree. Run the duplicate-definition guard and pytest over `tests/`, excluding `test_probe_modified_correlation_context` from conformance; run the diagnostic probe separately. Use the same `--cov` module selections and `--cov-branch` as the final regression. The benchmark scripts depend on inherited synthetic generators and test fixtures, which must be included in the archive.

Main benchmark runner arguments: `--sizes 300 3000 12000 30000 --repetitions 5 --timeout 300`. Instrumented runner: `--worker benchmark_mining_instrumented.py --sizes 300 --repetitions 1` and `--worker benchmark_mining_instrumented.py --sizes 12000 --repetitions 3`. Use the Docker constraints documented above. Run the supplied evidence verifier against the evidence directory.

Key evidence files:

- `mining-final-regression.log`, `mining-final-reproducibility.log`
- `mining-benchmark-environment.log`, `mining-benchmark-smoke.jsonl`, `mining-benchmark-smoke-summary.log`
- `mining-benchmark-full.jsonl`, `mining-benchmark-full-stderr.log`, `mining-benchmark-full-summary.csv`, `mining-benchmark-full-summary.log`
- `mining-benchmark-instrumented.jsonl`, `mining-benchmark-instrumented-stderr.log`, `mining-benchmark-phase-summary.csv`, `mining-benchmark-phase-summary.log`
- Intermediate RED/GREEN regression logs, baseline snapshots, patch diffs, duplicate-definition audit and original backups.

The evidence archive should include a SHA-256 manifest and a verified archive checksum. Peer reproduction, formal review and merge are pending.
