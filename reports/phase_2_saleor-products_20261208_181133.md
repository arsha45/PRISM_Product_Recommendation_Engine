# Phase 2: saleor-products (apply)

| Item | Value |
|---|---|
| Started (UTC) | 2026-12-08 12:41:35 |
| Duration | 493 s |
| Mode | apply |
| Scope | all products (2938 products, 20766 SKUs) |
| Repo commit | `4508769+uncommitted` |
| Dataset commit | `0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f` |
| catalog.csv SHA-256 | `903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824` |
| Result | OK |

## Counts

| What | Count |
|---|---|
| to create | 2929 |
| to update | 0 |
| unchanged | 9 |
| slug clashes (-w) | 0 |
| created | 2929 |
| updated | 0 |
| failed | 0 |
| id_map rows written / total | 20766 / 20766 |
| time (s) | 493 |

## Checks

| Check | Result | Detail |
|---|---|---|
| saleor products | PASS | 2938/2938 found once; duplicates 0; women products in Saleor 2938 (expected 2938) |
| saleor variants | PASS | 20766/20766 catalogue SKUs found exactly once; women variants in Saleor 20766 (expected 20766) |
| saleor prices | PASS | 20766 variants at price_inr in `women`; wrong 0 [] |
| saleor channels | PASS | listed in `women` only: 2938; other/missing listings: 0 [] |
| saleor-products idempotent | PASS | a re-run would create 0, update 0, leave 2938 unchanged |

## Problems

None.
