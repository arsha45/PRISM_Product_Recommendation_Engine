# Phase 2: odoo-prepare (apply)

| Item | Value |
|---|---|
| Started (UTC) | 2026-12-08 12:22:58 |
| Duration | 2 s |
| Mode | apply |
| Scope | all products (2938 products, 20766 SKUs) |
| Repo commit | `4508769+uncommitted` |
| Dataset commit | `0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f` |
| catalog.csv SHA-256 | `903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824` |
| Result | OK |

## Counts

| What | Count |
|---|---|
| changes | 2 |
| time (s) | 2 |

## Checks

| Check | Result | Detail |
|---|---|---|
| D-17 parameter | PASS | prism_sync.product_sync.exclude_categ_id = 22 (All / Women = 22) |

## Problems

None.

## State

- `All / Women`: missing
- `prism_sync.product_sync.exclude_categ_id`: unset

## Changes

- create category `All / Women`
- set `prism_sync.product_sync.exclude_categ_id` to the id of `All / Women`
