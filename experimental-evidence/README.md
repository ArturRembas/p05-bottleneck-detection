# WP-M2-08 — Dataset Upload Adapter

## Status

Experimental implementation based on Application Service
Contract 0.1.0-draft and repository baseline 42b5c81.

## Implemented functionality

- Application Service dependency injection.
- Dataset registration request adapter.
- Dataset profile response projection.
- Application-to-HTTP error translation.
- Preservation of existing upload validation.
- Fail-closed behavior when trusted context is unavailable.
- HTTP 501 behavior when no service is configured.

## Verification

- 8/8 new dataset adapter tests passed.
- 103/103 existing M1 contract tests passed.
- 111/111 combined tests passed in 0.65 seconds.
- Static OpenAPI specification and public schemas unchanged.

## Limitations

The application service is substituted by a test stub.
Actual profiling, persistence and authentication are not
implemented by this contribution.

The experimental core snapshot is required at runtime.
The test runner explicitly prioritizes that snapshot to
avoid conflicts with the existing repository core package.

HTTP 401/403 responses and public attribute representation
remain subject to final contract alignment.

The Starlette TestClient deprecation warning remains open.

This contribution does not imply completion of WP-M2-08.
