# Phase 2: saleor-media (apply)

| Item | Value |
|---|---|
| Started (UTC) | 2026-12-08 12:25:56 |
| Duration | 10 s |
| Mode | apply |
| Scope | pilot (9 products, 69 SKUs) |
| Repo commit | `4508769+uncommitted` |
| Dataset commit | `0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f` |
| catalog.csv SHA-256 | `903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824` |
| Result | OK |

## Counts

| What | Count |
|---|---|
| products not in Saleor yet (run saleor-products first) | 0 |
| products with work | 9 |
| images to upload | 37 |
| colour assignments pending (incl. after upload) | 21 |
| images uploaded | 37 |
| colour assignments made | 21 |
| time (s) | 10 |

## Checks

| Check | Result | Detail |
|---|---|---|
| images per product | PASS | 9/9 products have all 37 images; short []; not in Saleor [] |
| colour images assigned | PASS | 5 colour images; variant assignments missing 0 |
| saleor-media idempotent | PASS | a re-run would touch 0 products |

## Problems

None.
