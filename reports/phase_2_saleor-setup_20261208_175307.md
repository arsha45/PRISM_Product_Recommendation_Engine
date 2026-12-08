# Phase 2: saleor-setup (apply)

| Item | Value |
|---|---|
| Started (UTC) | 2026-12-08 12:23:09 |
| Duration | 31 s |
| Mode | apply |
| Scope | all products (2938 products, 20766 SKUs) |
| Repo commit | `4508769+uncommitted` |
| Dataset commit | `0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f` |
| catalog.csv SHA-256 | `903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824` |
| Result | OK |

## Counts

| What | Count |
|---|---|
| shared-object changes | 3 |
| new-object actions | 15 |
| time (s) | 31 |

## Checks

| Check | Result | Detail |
|---|---|---|
| saleor categories | PASS | root present; 90/90 below it; parents ok |
| saleor product types | PASS | 3/3 |
| saleor attributes | PASS | 10/10 attributes; value counts and slugs match |
| saleor-setup idempotent | PASS | 0 actions left after apply |

## Problems

None.

## Changes to shared objects (confirm separately)

- add warehouse `prism-central-dc` to channel `women` (its other channels stay)
- add channel `women` to shipping zone `India` (its other channels stay)
- list shipping method `Standard Delivery` in `women` at ₹0 (its other listings stay)

## New women objects

- create channel `women` (Women, INR, IN), settings copied from `online`
- create 91 categories (root `women` + 90 below it)
- create attribute `w-colour` (Colour, DROPDOWN) with 709 values
- create attribute `w-size` (Size, DROPDOWN) with 80 values
- create attribute `w-material` (Material, DROPDOWN) with 309 values
- create attribute `w-fit` (Fit, DROPDOWN) with 26 values
- create attribute `w-style` (Style, DROPDOWN) with 178 values
- create attribute `w-pattern` (Pattern, DROPDOWN) with 94 values
- create attribute `w-length` (Length, DROPDOWN) with 23 values
- create attribute `w-silhouette` (Silhouette, DROPDOWN) with 235 values
- create attribute `w-season` (Season, DROPDOWN) with 18 values
- create attribute `w-closure` (Closure, DROPDOWN) with 74 values
- create product type `womens-apparel` (Women's Apparel), tax class 'India GST (included in price)'
- create product type `womens-footwear` (Women's Footwear), tax class 'India GST (included in price)'
- create product type `womens-accessories` (Women's Accessories), tax class 'India GST (included in price)'
