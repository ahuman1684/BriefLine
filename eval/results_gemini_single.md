# Evaluation

Provider: `gemini: gemini-3.5-flash-lite` · harness: `single` · 12 AI calls

Rows recall 28/28 (100%) · questions recall 12/12 (100%) · must-not violations 0

| Email | Rows found | Questions found | Must-not violations | Rows total | Verified / designer / failed | Unexpected pixel changes | AI calls | Asks covered | AI kept / judged out | Time |
|---|---|---|---|---|---|---|---|---|---|---|
| 01_sample_official | 14/14 | 7/7 | 0 | 25 | 4 / 4 / 0 | 0 | 3 | n/a | 4 / 0 | 18.7s |
| 02_wrong_old_weight | 5/5 | 2/2 | 0 | 14 | 0 / 4 / 0 | 0 | 3 | n/a | 3 / 0 | 19.5s |
| 03_new_allergen | 4/4 | 2/2 | 0 | 8 | 1 / 0 / 0 | 0 | 3 | n/a | 2 / 0 | 8.5s |
| 04_claim_conflict | 5/5 | 1/1 | 0 | 10 | 1 / 1 / 0 | 0 | 3 | n/a | 3 / 0 | 14.8s |

- **01_sample_official**: missed nothing; violations none
- **02_wrong_old_weight**: missed nothing; violations none
- **03_new_allergen**: missed nothing; violations none
- **04_claim_conflict**: missed nothing; violations none
