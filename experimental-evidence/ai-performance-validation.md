# P05 — AI Performance Context Validation

## Configuration

- Application Service: WP-M2-07.11f.
- AI prompt version: p05-demo-ai-0.1.3.
- Model: gemini-3.5-flash-lite.
- Previous integration commit: 98a15c8.

## Automated verification

33 regression tests passed, including four new AI tests.

## Manual live evaluation

Four question scenarios were evaluated successfully:

1. Distinction between processing duration and queue waiting.
2. Identification of Inspection as the activity with the
   longest mean processing duration.
3. Recognition of insufficient evidence for capacity assessment.
4. Abstention on an unrelated general-knowledge question.

The operator reviewed the generated statements and their
deterministic evidence references.

## Limitations

Generated wording may vary between repeated requests.
Evidence reference validation does not guarantee semantic accuracy.
Comparative statements may require more complete citations.
The evaluation is limited to a controlled synthetic dataset.
Live HTTP success is transport evidence, not proof of correctness.

No case-level information is sent to the external provider.
