# Phase 2: odoo-products (apply)

| Item | Value |
|---|---|
| Started (UTC) | 2026-12-08 12:29:40 |
| Duration | 8 s |
| Mode | apply |
| Scope | pilot (9 products, 69 SKUs) |
| Repo commit | `4508769+uncommitted` |
| Dataset commit | `0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f` |
| catalog.csv SHA-256 | `903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824` |
| Result | OK |

## Counts

| What | Count |
|---|---|
| attribute W Colour | create with 709 values |
| attribute W Size | create with 80 values |
| attribute W Material | create with 309 values |
| attribute W Fit | create with 26 values |
| attribute W Style | create with 178 values |
| attribute W Pattern | create with 94 values |
| attribute W Length | create with 23 values |
| attribute W Silhouette | create with 235 values |
| attribute W Season | create with 18 values |
| attribute W Closure | create with 74 values |
| Odoo categories to create | 90 |
| templates to create | 9 |
| templates existing | 0 |
| templates to update | 0 |
| templates created | 9 |
| templates updated | 0 |
| combinations pruned (unlinked) | 2 |
| combinations archived | 0 |
| default_code set | 69 |
| price_extra values set | 4 |
| id_map rows written / total | 69 / 69 |
| time (s) | 8 |

## Checks

| Check | Result | Detail |
|---|---|---|
| D-17 parameter set | PASS | prism_sync.product_sync.exclude_categ_id = 22; All / Women = 22 |
| odoo templates | PASS | 9/9 templates with external id |
| odoo variants | PASS | 69 active variants (expected 69); templates with wrong count [] |
| odoo default_code | PASS | set on 69/69, unique True |
| odoo prices | PASS | lst_price = price_inr for 69 variants; wrong 0 [] |

## Problems

None.
