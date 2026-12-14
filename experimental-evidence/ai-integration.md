# P05 — Experimental AI Integration

## Baseline

- Application Service: WP-M2-07.10.
- Deterministic integration: commit 67e0b2c.
- AI implementation: p05-demo-ai-0.1.1.
- Model: Gemini 3.8 Flash.

## Implemented functionality

- Centralized LLM gateway.
- Structured JSON output and Pydantic validation.
- AI-assisted semantic mapping.
- Manual mapping fallback.
- Human confirmation and independent ingestion authorization.
- Grounded explanations based on deterministic evidence.
- Evidence reference validation.
- Explicit consent for external model invocation.

## Verification

- 14 automated AI integration tests passed.
- Live semantic mapping: HTTP 200.
- Live grounded explanation: HTTP 200.
- Deterministic analysis remains independently operational.

## Resolved technical issue

The initial explanation integration encountered provider
and output-validation failures. Explicit structured output
schemas were introduced in version 0.1.1.

## Limitations

AI invocation is restricted to the verified synthetic dataset.
Mapping semantics and resource roles require human declaration.
The explanation assistant supports predefined questions.
Evidence reference validation does not establish semantic accuracy.
LangGraph orchestration and RAG are not implemented.
Production authentication and persistent storage remain pending.
