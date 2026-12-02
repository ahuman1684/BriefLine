# Esko AIForge 500-product benchmark

Validator: `briefline.checks.content_match` (no LLM). 500 records in 2.1s (4 ms per product, parallel).

| Split | Records | Status accuracy | Finding precision | Finding recall | F1 | False alarms on PASS |
|---|---|---|---|---|---|---|
| train | 350 | 100.0% | 100.0% | 99.8% | 99.9% | 0.0% |
| validation | 75 | 100.0% | 100.0% | 100.0% | 100.0% | 0.0% |
| test | 75 | 100.0% | 100.0% | 100.0% | 100.0% | 0.0% |
| all | 500 | 100.0% | 100.0% | 99.9% | 99.9% | 0.0% |

| Issue type | Detected |
|---|---|
| ALLERGEN_STATEMENT_MISSING | 44/44 |
| BARCODE_MISMATCH | 71/71 |
| CLAIM_ADDED | 61/61 |
| CLAIM_MISSING | 58/58 |
| INGREDIENT_MISSING | 61/61 |
| NET_QUANTITY_MISMATCH | 52/52 |
| NUTRIENT_MISSING | 52/52 |
| NUTRITION_VALUE_MISMATCH | 48/49 |
| OCR_AMBIGUITY | 80/80 |
| PRODUCT_NAME_MISMATCH | 53/53 |
| SERVING_SIZE_MISMATCH | 56/56 |
| STORAGE_INSTRUCTION_MISSING | 63/63 |

Status confusion (expected → predicted): FAIL→FAIL: 320, PASS→PASS: 100, REVIEW→REVIEW: 80
