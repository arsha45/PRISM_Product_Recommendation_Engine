# Phase 2: odoo-products (apply)

| Item | Value |
|---|---|
| Started (UTC) | 2026-12-08 13:07:07 |
| Duration | 38 s |
| Mode | apply |
| Scope | all products (2938 products, 20766 SKUs) |
| Repo commit | `4508769+uncommitted` |
| Dataset commit | `0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f` |
| catalog.csv SHA-256 | `903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824` |
| Result | OK |

## Counts

| What | Count |
|---|---|
| Odoo categories to create | 0 |
| templates to create | 0 |
| templates existing | 2938 |
| templates to update | 0 |
| templates created | 0 |
| templates updated | 0 |
| combinations pruned (unlinked) | 0 |
| combinations archived | 0 |
| default_code set | 0 |
| price_extra values set | 0 |
| id_map rows written / total | 20766 / 20766 |
| time (s) | 38 |

## Checks

| Check | Result | Detail |
|---|---|---|
| D-17 parameter set | PASS | prism_sync.product_sync.exclude_categ_id = 22; All / Women = 22 |
| odoo templates | PASS | 2938/2938 templates with external id |
| odoo variants | PASS | 20766 active variants (expected 20766); templates with wrong count [] |
| odoo default_code | PASS | set on 20766/20766, unique True |
| odoo prices | PASS | lst_price = price_inr for 20766 variants; wrong 0 [] |
| odoo counts (All / Women) | PASS | templates 2938 (expected 2938), active variants 20766 (expected 20766) |

## Problems

None.
