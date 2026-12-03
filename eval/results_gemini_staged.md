# Evaluation

Provider: `gemini: gemini-3.5-flash-lite` · harness: `staged` · 24 AI calls

Rows recall 28/28 (100%) · questions recall 12/12 (100%) · must-not violations 0

| Email | Rows found | Questions found | Must-not violations | Rows total | Verified / designer / failed | Unexpected pixel changes | AI calls | Asks covered | AI kept / judged out | Time |
|---|---|---|---|---|---|---|---|---|---|---|
| 01_sample_official | 14/14 | 7/7 | 0 | 22 | 4 / 4 / 0 | 0 | 6 | 5/5 | 1 / 0 | 17.4s |
| 02_wrong_old_weight | 5/5 | 2/2 | 0 | 14 | 0 / 4 / 0 | 0 | 6 | 2/2 | 3 / 0 | 26.1s |
| 03_new_allergen | 4/4 | 2/2 | 0 | 9 | 1 / 0 / 0 | 0 | 6 | 2/2 | 3 / 0 | 16.8s |
| 04_claim_conflict | 5/5 | 1/1 | 0 | 11 | 1 / 1 / 0 | 0 | 6 | 2/2 | 4 / 0 | 25.7s |

- **01_sample_official**: missed nothing; violations none
- **02_wrong_old_weight**: missed nothing; violations none
- **03_new_allergen**: missed nothing; violations none
- **04_claim_conflict**: missed nothing; violations none
