# P05 — Detector performance evaluation protocol

**Checkpoint:** WP-M2-06.14b · **Status:** candidate protocol; Docker smoke and full measurements pending.

## Scope

The uninstrumented volume experiment extends the WP-M2-05 benchmark without changing the existing synthetic generator, ingestion helpers, mining service, application code or pytest collection. The detector is the integrated internal service `run_detection`, including defensive projection and model validation. L1 and L2 are separate evidence categories; L3 remains not assessed. The benchmark does not establish a production SLA, causal bottleneck detection accuracy, external authorization, or concurrency performance.

## Matrix and environment

- P1 completion-only; P2 inline endpoints; P3 correlated lifecycle observations.
- CSV/XES; 300, 3,000, 12,000 and 30,000 observations; five independent workers per cell (120 main workers).
- Smoke: 300 observations, two independent workers per cell (12 workers).
- Default policy version 0.1.0, minimum observations and distinct cases both 3.
- Same image ID as WP-M2-05, network disabled, 8 GiB container memory limit and no additional swap; OMP/OpenBLAS/MKL thread settings 1; hash seed 0; 300 s timeout per worker. Execution order is randomized deterministically within each size and repetition using the inherited seed.
- Dataset generation, imports, mapping and policy construction excluded from timing. Cold here means first detector invocation in a fresh worker after mining, not a cold OS cache.
- Primary end-to-end timing is elapsed wall time from ingestion through detection, excluding serialization and validation of the serialized output. It includes minor between-phase bookkeeping. Mining-pipeline timing follows the inherited definition. Incremental overhead is detection time divided by the sum of ingestion and integrated mining service times.
- Secondary warm measurements use an extra untimed call followed by three timed calls in the same worker, after primary measurements and audits. Aggregate per-worker medians across independent workers; do not treat these as independent observations. This secondary experiment is not included in primary timings.
- Serialization and round-trip validation of DetectionResult measured separately. Mining serialization for historical fingerprint comparison occurs after primary timing and RSS samples.
- Linux ru_maxrss is a process high-water mark, not a phase allocation. Report the incremental increase in the high-water mark between mining and detection, not detector-owned memory; zero increase does not imply zero allocation. Final peak includes later audits and warm measurements and is not directly comparable with WP-M2-05 final peak (which included a mining round-trip).
- Report medians, minima, maxima, means and inclusive-quartile IQR. Five independent repetitions support descriptive statistics only.

## Acceptance

The worker checks the independent arithmetic oracle for the fixed generator: five activities; five cyclic transitions for P1/P2, plus five self-transitions for P3. Adjacent gaps are 1,200 s in P1/P2; P3 self-transitions alternate 300/600 s (mean 450 s), cross-activity gaps 300 s. P2/P3 queue intervals are 300 s; P1 must retain an unavailable waiting inventory. Exact support, duration totals, dense ranks, provenance, round-trip and repeated warm output equality are checked. Mining source immutability during warm calls is checked directly; the primary result is compared to the accepted historical MiningResult fingerprint after the primary call.

The independent standard-library verifier checks the full historical JSONL checksum, exact matrix, stable source/mining fingerprints and supports, detector fingerprints across repetitions, cross-format analytical equivalence (excluding only detector provenance), format-specific full fingerprints, expected counts, valid timing and monotonic high-water marks. It reconstructs a new CSV; never overwrite existing evidence. Full verification additionally requires the accepted smoke JSONL.

The inherited generator fixes activity cardinality and trace length. Volume measurements cannot establish scaling with number of targets; a separate structural-cardinality experiment is planned for 06.14c. No arbitrary latency threshold is imposed. No new pytest cases or core changes are included. The final cumulative regression and evidence archive remain pending.

## Tools

`benchmark_detection.py` — worker; `run_detection_benchmark.py` — sequential subprocess orchestration; `verify_detection_benchmark.py` — independent validation/aggregation. Run from the sandbox with the accepted Docker image, using the flags documented above. `P05_BENCHMARK_ROOT` optionally points to the read-only workspace. `verify-06.14b.sh` runs smoke acceptance and installs only new files after verification. Main matrix runner arguments: `--sizes 300 3000 12000 30000 --repetitions 5 --timeout 300`. Full verifier: `RAW BASELINE SUMMARY --mode full --smoke SMOKE`.
