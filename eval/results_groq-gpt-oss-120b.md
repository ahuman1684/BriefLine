# Evaluation

Provider: `groq: openai/gpt-oss-120b`

Rows recall 28/28 (100%) · questions recall 12/12 (100%) · must-not violations 0

| Email | Rows found | Questions found | Must-not violations | Rows total | Verified / designer / failed | Unexpected pixel changes | AI cost | Time |
|---|---|---|---|---|---|---|---|---|
| 01_sample_official | 14/14 | 7/7 | 0 | 22 | 4 / 4 / 0 | 0 | $0.0000 | 16.2s |
| 02_wrong_old_weight | 5/5 | 2/2 | 0 | 16 | 0 / 4 / 0 | 0 | $0.0000 | 7.0s |
| 03_new_allergen | 4/4 | 2/2 | 0 | 11 | 1 / 0 / 0 | 0 | $0.0000 | 6.8s |
| 04_claim_conflict | 5/5 | 1/1 | 0 | 11 | 1 / 1 / 0 | 0 | $0.0000 | 11.9s |

- **01_sample_official**: missed nothing; violations none
- **02_wrong_old_weight**: missed nothing; violations none
- **03_new_allergen**: missed nothing; violations none
- **04_claim_conflict**: missed nothing; violations none
