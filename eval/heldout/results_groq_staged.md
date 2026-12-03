# Evaluation

Provider: `groq: openai/gpt-oss-120b` · harness: `staged` · 27 AI calls

Rows recall 3/10 (30%) · questions recall 0/2 (0%) · must-not violations 0

| Email | Rows found | Questions found | Must-not violations | Rows total | Verified / designer / failed | Unexpected pixel changes | AI calls | Asks covered | AI kept / judged out | Time |
|---|---|---|---|---|---|---|---|---|---|---|
| h1_casual_smaller_pack | 0/4 | 0/1 | 0 | 0 | 0 / 0 / 0 | 0 | 6 | 0/2 | 0 / 0 | 18.0s |
| h2_numbered_updates | 1/2 | 0/0 | 0 | 2 | 1 / 0 / 0 | 0 | 5 | 1/2 | 0 / 0 | 15.7s |
| h3_retracted_claim | 2/2 | 0/0 | 0 | 3 | 0 / 2 / 0 | 0 | 4 | 1/1 | 0 / 0 | 13.6s |
| h4_vague_request | 0/0 | 0/1 | 0 | 0 | 0 / 0 / 0 | 0 | 6 | 0/2 | 0 / 0 | 17.9s |
| h5_nutrition_update | 0/2 | 0/0 | 0 | 0 | 0 / 0 / 0 | 0 | 6 | 0/2 | 0 / 0 | 18.0s |

- **h1_casual_smaller_pack**: missed Net weight 400 g in US units, Servings per container, Allergen statement replaced, New GTIN needed, Barcode not mentioned; violations none
- **h2_numbered_updates**: missed Oat flakes 72%; violations none
- **h3_retracted_claim**: missed nothing; violations none
- **h4_vague_request**: missed Asks for the tagline wording; violations none
- **h5_nutrition_update**: missed Sodium 40mg, Total fat 12g; violations none

> **Invalid run:** the Groq free-tier token limit was reached, so every call fell back to the rule-based extractor (the score equals the offline mock). It is not a model result.
> The last valid Groq staged held-out run (before the 79%→72% fix) scored 10/10 rows, 1/2 questions, 0 must-not.
