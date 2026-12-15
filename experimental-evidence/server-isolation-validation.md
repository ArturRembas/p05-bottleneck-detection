# REV-25-09 — FastAPI Application Isolation

## Reviewed baselines

Integration: 0e56f964f3a64bb0a6e674b18ff1c6225846586e
Backend: 498ab5542ca31ebdfc2e36d7d32753b9a4220485

## Root cause

Multiple server modules shared and mutated a single
FastAPI application instance, causing lifespan and
authentication interference during unified regression.

## Correction

Independent application factories reuse existing routers
and exception handlers without sharing application state.

Authentication and Application Service contracts remain
unchanged.

## Verification

A local virtual merge of the integration and backend
baselines was tested in the independently rebuilt
PR #40 development environment.

- 3516 passed.
- 1 historical diagnostic deselected.
- 1 existing deprecation warning.
- 0 failures.
- 0 setup errors.
- 17 new application isolation tests.
- Levy-specific tests included.
- Single pytest process.
- Network disabled.

Recorded execution time: 30.12 seconds.

## Remaining gates

Independent reviewer reproduction and final backend
reconciliation remain required.

No backend implementation changes are included in this fix.
