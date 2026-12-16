# Gemini Model Selection

## Configuration

The Gemini model is configurable through P05_GEMINI_MODEL.
An explicit allowlist restricts supported model identifiers.

Selected demonstration model: gemini-3.5-flash-lite.

## Diagnostic observations

- Gemini 3.8 Flash: timeout or HTTP 503.
- Gemini 3.6 Flash: successful response in 51.57 s.
- Gemini 3.5 Flash-Lite: successful response in 1.22 s.

Single diagnostic observations, not a performance benchmark.

## Validation

- 29 automated regression tests passed.
- Live semantic mapping and grounded explanation verified.
- Custom questions successfully answered.
- Out-of-scope question produced an abstention.

## Limitations

Semantic accuracy requires further evaluation.
Absence of queue waiting evidence does not exclude
a capacity constraint.
External provider availability is not guaranteed.
No automatic model fallback is implemented.
