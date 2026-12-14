# P05 — Live Deterministic Integration

## Baseline

- Application Service: WP-M2-07.10 integration handoff.
- Application Protocol: 0.1.0-draft.
- Previous REST adapter commit: 4ec5fef.
- Runtime: Python 3.14.4, Podman, FastAPI, Streamlit.

## Verified workflow

CSV upload, structural profiling, semantic mapping,
human confirmation, independent ingestion authorization,
deterministic analysis and revision-bound result retrieval.

## Verification evidence

- 111 API regression tests passed.
- 22 Application Service runtime tests passed.
- 6 experimental HTTP workflow tests passed.
- Live Streamlit-to-FastAPI workflow completed successfully.
- All seven workflow HTTP requests returned status 200.
- Modified queue observations changed the detector results.

## Manufacturing dataset

Synthetic manufacturing event log:
12 production orders, 60 events, 5 activities.

- L1: Welding -> Inspection, mean observed gap 1200 s.
- L2: Welding, mean queue waiting 165 s.
- L3: Not assessed.

Results computed by the operational deterministic core,
not loaded from precomputed analytical artifacts.

## Limitations

Experimental local integration, not an official release.
Requires the independently supplied WP-M2-07.10 handoff.
Local single-user credential and volatile backend storage.
Experimental REST contracts remain subject to review.
No operational AI layer or external publication.
No per-activity processing duration endpoint.
