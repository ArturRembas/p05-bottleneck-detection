# P05 — Experimental Two-Container Demo

## Status

This configuration is an experimental, single-user research
demonstration. It is not a production deployment.

The demo uses:
- FastAPI backend with the validated Deterministic Core
  and Application Service.
- Streamlit frontend communicating exclusively through REST.
- Hash-locked container environments.
- A shared local demonstration token.

## Prerequisites

The backend image and source checkout must contain the
integrated PR #41 and PR #42 implementations.

The experimental frontend image must be built separately.

Current validated images:
- localhost/p05-pr40:dev
- localhost/p05-pr25:frontend
- localhost/p05-pr25:frontend-polished

These are local image names, not published artifacts.

## Configuration

Create a private file at `.local/p05-demo.env`
containing:

P05_DEMO_TOKEN=<random-token-at-least-32-characters>
P05_DEMO_SOURCE_DIR=<absolute-path-to-integrated-source>
P05_DEMO_FRONTEND_PORT=18501
P05_DEMO_PROJECT=p05demo

Never commit this file or real credentials.

The source directory is an integrated checkout of the
experimental REST/UI layer and the validated Core and
Application Service. Until backend PRs are merged, it
must be prepared separately.

## Starting the demo

From the repository root:

    set -a
    . .local/p05-demo.env
    set +a

    podman compose \
      --env-file .local/p05-demo.env \
      -f compose.demo.yaml \
      -p "$P05_DEMO_PROJECT" \
      up -d --no-build

Open:

    http://127.0.0.1:18501

## Stopping the demo

    podman compose \
      --env-file .local/p05-demo.env \
      -f compose.demo.yaml \
      -p "$P05_DEMO_PROJECT" \
      down

Stopping the backend destroys the in-memory analysis
state. Dataset registration, mapping confirmation,
authorization and analysis must then be repeated.

## Known limitations

- Single-user demonstration authentication only.
- Results and session state are process-local and volatile.
- The experimental REST API is not the final public contract.
- AI-assisted mapping requires separately configured Gemini
  credentials and external connectivity.
- Manual mapping and deterministic analysis do not require AI.
- Levy 2014 timestamps use an explicitly declared exploratory
  timezone assumption; the source timezone is not established.
- L1 observed intervals do not establish causal bottlenecks.
- L2 requires admissible queue-entry evidence.
- L3 capacity constraints are not assessed.

## Verified evidence

Independent verification covered:
- Two-container HTTP communication.
- Authentication boundaries.
- CSV upload with matching SHA-256.
- Mapping review and confirmation.
- Separate ingestion authorization.
- Real PM4Py mining and bottleneck detection.
- Synthetic expected L1 and L2 results.
- Browser-based Levy 2014 analysis.
- Dashboard performance and evidence limitations.

The tested virtual integration is not equivalent to
final acceptance of a merged production deployment.
