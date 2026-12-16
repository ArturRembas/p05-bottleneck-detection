# P05 — Integrated Dashboard

## Baseline

- Application Service: WP-M2-07.11f.
- AI services: 0.1.2.
- Dashboard queries: 0.1.0.
- Previous AI integration commit: 12dec49.

## Verification

- Application Service: 111 tests passed.
- Deterministic REST workflow: 117 tests passed.
- AI integration: 22 tests passed.
- Dashboard HTTP queries: 7 tests passed.
- Total: 257 passed across the four suites.
- Live dashboard queries: HTTP 200.

## Implemented functionality

- Activity processing and queue waiting statistics.
- Paginated case inventory.
- Individual case observations and eligible intervals.
- Revision-bound read-only queries.
- No analytical re-execution during dashboard queries.
- Custom AI questions with evidence validation.

## Limitations

Requires the independently supplied WP-M2-07.11f handoff
applied to the WP-M2-07.10 baseline.
Experimental local single-user runtime.
Live custom AI questions encountered a provider timeout.
Production authentication and persistence remain pending.
Official REST contract unchanged.
