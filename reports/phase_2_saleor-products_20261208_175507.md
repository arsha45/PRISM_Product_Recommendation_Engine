# Phase 2: saleor-products (apply)

| Item | Value |
|---|---|
| Started (UTC) | 2026-12-08 12:25:09 |
| Duration | 5 s |
| Mode | apply |
| Scope | pilot (9 products, 69 SKUs) |
| Repo commit | `4508769+uncommitted` |
| Dataset commit | `0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f` |
| catalog.csv SHA-256 | `903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824` |
| Result | OK |

## Counts

| What | Count |
|---|---|
| to create | 9 |
| to update | 0 |
| unchanged | 0 |
| slug clashes (-w) | 0 |
| created | 9 |
| updated | 0 |
| failed | 0 |
| id_map rows written / total | 69 / 69 |
| time (s) | 5 |

## Checks

| Check | Result | Detail |
|---|---|---|
| saleor products | PASS | 9/9 found once; duplicates 0 |
| saleor variants | PASS | 69/69 catalogue SKUs found exactly once |
| saleor prices | PASS | 69 variants at price_inr in `women`; wrong 0 [] |
| saleor channels | PASS | listed in `women` only: 9; other/missing listings: 0 [] |
| saleor-products idempotent | PASS | a re-run would create 0, update 0, leave 9 unchanged |

## Problems

None.
