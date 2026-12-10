# P05 — M2 Frontend Feasibility Experiment

## Project

- Course: Complex Systems Design
- University: University of Camerino
- Framework: AI Puzzle Framework
- Project: P05 — Bottleneck Detection in Processes
- Scope: WP-M2-09 preliminary feasibility assessment
- Contributor: Diego Marinozzi
- Status: Experimental, December 2026

## Purpose

This prototype evaluates the feasibility of semantic mapping
and process discovery visualization before the operational
integration of FastAPI and the Deterministic Analysis Service.

## Implemented functionality

- CSV structural preview.
- Manual canonical field mapping.
- Timestamp semantics and parsing configuration.
- SHA-256 dataset identification.
- Versioned mapping proposal export.
- Frequency Directly-Follows Graph visualization.
- Activity and transition frequency tables.
- Interactive frequency filtering.
- Analytical coverage, limitations and provenance.
- Unified Streamlit multipage navigation.

## Environment

The experiment was executed on Fedora using:

- Python 3.14.10
- Streamlit 1.67.0
- Pandas 3.1.1
- Podman 5.8.9

The recorded frontend dependencies are available in
evidence/frontend-baseline-requirements.txt.

## Running the demonstration

Run the following commands from this directory:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r evidence/frontend-baseline-requirements.txt
python -m streamlit run app/main.py --server.port 8502 --server.maxUploadSize 50
```

Open http://localhost:8502.

For Semantic Mapping, upload inputs/completion_only.csv
and configure:

- Case identifier: case_id
- Activity: activity
- Timestamp: timestamp
- Case notion: production order
- Timestamp semantics: completion
- Timestamp format: iso8601
- Encoding: UTF-8
- Delimiter: comma

The mapping must remain an unconfirmed proposal.

For Process Discovery, select the reference DFG or
one of the four additional topology cases.

## Verification results

| Verification | Result |
|---|---|
| Original frequency DFG tests | 27/27 passed |
| Additional deterministic DFG cases | 4/4 passed |
| Mapping compatibility and integrity checks | 5/5 passed |
| Manual negative mapping smoke checks | 5/5 passed |
| Multipage navigation | Manually verified |
| Python syntax validation | Passed |

Automated execution logs are included in evidence/.
Manual smoke checks were confirmed by the experiment author.

## Analytical provenance

The DFG artifacts were generated using the experimental
WP-M2-05 Deterministic Core snapshot shared by Artur Rembas.

The original source archive checksum is recorded in
evidence/source-archive.sha256.

The export scripts are retained for traceability. Regenerating
the analytical artifacts requires the original core snapshot
and its compatible backend environment, which are not bundled
with this package.

## Limitations

This is not an operational end-to-end application.

The mapping and DFG components remain independent.
The dashboard loads previously generated deterministic
artifacts rather than live REST responses.

Trusted mapping confirmation, ingestion authorization,
analysis execution and AI integration are not implemented here.

XES mapping, lifecycle configuration, malformed payload handling
and large-scale graph visualization require further validation.

The experimental layout is not the final approved UI design.

## Integration roadmap

- WP-M2-07: Application Service
- WP-M2-08: FastAPI adapters and integration tests
- WP-M2-09: Operational Streamlit frontend

The Application Service contract 0.1.0-draft constitutes
the preliminary shared integration baseline.

## Related project items

- PR #10: OpenAPI contract baseline
- PR #18: M1 decoupled frontend scaffold
- Issue #22: M2 implementation proposal and experimental evidence

This experiment does not imply formal completion of WP-M2-09
or acceptance of the M2 milestone.
