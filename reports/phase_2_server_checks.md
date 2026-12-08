# Phase 2: server-checks (dry run)

| Item | Value |
|---|---|
| Started (UTC) | 2026-12-08 11:55:07 |
| Duration | 26 s |
| Mode | dry run (nothing written) |
| Scope | all products (2938 products, 20766 SKUs) |
| Repo commit | `4508769+uncommitted` |
| Dataset commit | `0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f` |
| catalog.csv SHA-256 | `903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824` |
| Result | OK (checks 2 and 3 verified by hand with sudo) |

## Counts

| What | Count |
|---|---|
| time (s) | 26 |

## Checks

| Check | Result | Detail |
|---|---|---|
| 1 disk for images | PASS | 50/50 sampled, mean 175 KB, max 506 KB -> ~2.35 GB for 14102 images (+ Saleor thumbnails); free 117 GB on /var/snap/docker/common (volume `saleor-media`) |
| 7 HTTPS to cdn.shopify.com | PASS | 50 HEAD 200, 0 failed [] |
| 2 live product_sync.py | PASS (manual) | Checked with sudo 2026-12-08: live SHA-256 3184292de41a53ca… = develop 3184292de41a53ca…; domain at L57-61 (spec says L40-45; same code, lines moved by the grocery channel_prices block). Automated check said: MANUAL: run `sudo sha256sum /opt/odoo17/custom-addons/prism_saleor_connector/models/product_sync.py`; develop is 3184292de41a53ca |
| 3 odoo.conf workers/limits | PASS (manual) | Checked with sudo 2026-12-08: workers=3, max_cron_threads=1, limit_time_cpu=600, limit_time_real=600. Automated check said: MANUAL: run `sudo grep -E 'workers\|limit_time' /etc/odoo/odoo.conf` |
| 3 group_product_variant | PASS | enabled for the integration user |
| 3 Odoo user rights | PASS | user `admin` (uid 2); has ['Administration / Settings', 'Inventory / Administrator', 'Technical / Manage Product Variants']; missing [] |
| 5 Saleor app permissions | PASS | app `prism-loader`, Saleor 3.23.36; missing none |
| 5 productBulkCreate | PASS | args ['errorPolicy', 'products']; the schema declares no item limit, so the pilot measures it (chunk 20); upload limit: none declared, largest sampled image 506 KB |
| 6 stock worker + cron | PASS | stock_worker pids ['821687']; cron 'PRISM Sync: stock' active=True every 2 minutes, last 2026-12-08 11:53:46 |
| 6 warehouse links | PASS | 10 Saleor warehouses carry an Odoo code; Odoo codes without a link: none |
| 8 slug clashes | PASS | 0 of 2938 handles already used by another product -> `-w`; 0 of those `-w` slugs also taken; 0 owned by women products |
| 8 SKU clashes | PASS | Saleor: 0 catalogue SKUs exist (0 on non-women products); Odoo: 0 catalogue SKUs exist as default_code |

## Problems

None.

## 4 Odoo warehouses

| code | name | stock location | linked Saleor warehouse |
|---|---|---|---|
| S001 | PRISM Superstore Mumbai Central | S001/Stock | prism-superstore-mumbai-central |
| S002 | PRISM Superstore Delhi NCR | S002/Stock | prism-superstore-delhi-ncr |
| S003 | PRISM Express Bangalore Koramangala | S003/Stock | prism-express-bangalore-koramangala |
| S004 | PRISM Superstore Pune Wakad | S004/Stock | prism-superstore-pune-wakad |
| S005 | PRISM Superstore Hyderabad Gachibowli | S005/Stock | prism-superstore-hyderabad-gachibowli |
| S006 | PRISM Superstore Chennai OMR | S006/Stock | prism-superstore-chennai-omr |
| S007 | PRISM Superstore Kolkata New Town | S007/Stock | prism-superstore-kolkata-new-town |
| S008 | PRISM Express Ahmedabad SG Highway | S008/Stock | prism-express-ahmedabad-sg-highway |
| S009 | PRISM Superstore Jaipur Tonk Road | S009/Stock | prism-superstore-jaipur-tonk-road |
| S010 | PRISM Online Store | S010/Stock | prism-central-dc |
| WH | My Company | WH/Stock | — none — |

## 4 Saleor warehouses

| slug | name | externalReference | channels | shipping zones |
|---|---|---|---|---|
| prism-superstore-pune-wakad | PRISM Superstore Pune Wakad | S004 | store-pickup | India |
| prism-superstore-mumbai-central | PRISM Superstore Mumbai Central | S001 | store-pickup | India |
| prism-superstore-kolkata-new-town | PRISM Superstore Kolkata New Town | S007 | store-pickup | India |
| prism-superstore-jaipur-tonk-road | PRISM Superstore Jaipur Tonk Road | S009 | store-pickup | India |
| prism-superstore-hyderabad-gachibowli | PRISM Superstore Hyderabad Gachibowli | S005 | store-pickup | India |
| prism-superstore-delhi-ncr | PRISM Superstore Delhi NCR | S002 | store-pickup | India |
| prism-superstore-chennai-omr | PRISM Superstore Chennai OMR | S006 | store-pickup | India |
| prism-express-bangalore-koramangala | PRISM Express Bangalore Koramangala | S003 | store-pickup | India |
| prism-express-ahmedabad-sg-highway | PRISM Express Ahmedabad SG Highway | S008 | store-pickup | India |
| prism-central-dc | PRISM Online Store | S010 | fmcg, online, outlet, social | India |

## 4 Saleor shipping zones

| name | id | countries | channels | warehouses | methods (channel: price) |
|---|---|---|---|---|---|
| Default | U2hpcHBpbmdab25lOjE= | US |  | 0 | Default () |
| India | U2hpcHBpbmdab25lOjI= | IN | fmcg, online, outlet, social, store-pickup | 10 | Standard Delivery (online: 0, social: 0, outlet: 0, fmcg: 150); Free Delivery (fmcg: 0) |

## 6 PRISM crons

| name | active | every | last run |
|---|---|---|---|
| PRISM Sync: order status | True | 5 minutes | 2026-12-08 11:53:46 |
| PRISM Sync: outbox purge | True | 1 weeks | 2026-12-05 16:01:22 |
| PRISM Sync: products | True | 10 minutes | 2026-12-08 11:50:21 |
| PRISM Sync: stock | True | 2 minutes | 2026-12-08 11:53:46 |

## 9 Baseline products per channel

| channel | products |
|---|---|
| online | 22910 |
| social | 22540 |
| outlet | 2529 |
| fmcg | 5714 |
| store-pickup | 22538 |

## Women objects already in Saleor/Odoo

- Saleor channel `women`: missing
- Saleor categories (root + 90): 0 exist
- Saleor attributes w-*: none
- Saleor product types: none
- Odoo category `All / Women`: missing
- Odoo param `prism_sync.product_sync.exclude_categ_id`: unset
- Odoo external ids `prism_women.*`: 0

## Notes

- Phase 1 rebuilt on .76: `catalog.csv` SHA-256 `903add53…3824` matches §2.3. `attribute_schema.json` is `ee74d695…0d57`, not the spec's `ea019d3d…50d5` (pipeline repeat check passes; Phase 2 does not read it). User decision: note and continue.
- `saleor_image_upload.py` (PRISM_GROCERY_VOICE_POC) is not on .76; the Saleor client was written from scratch (user decision).
- Saleor and Odoo credentials copied from prism-sync's `.env` (Saleor app `prism-loader`, Odoo user `admin`).
- prism-sync subscribes only to order and customer webhooks in Saleor; product creation in Saleor does not flow back to Odoo.
- Live `product_sync.py` now has a grocery branch (`FMCG / Grocery` -> online, fmcg); the D-17 domain filter applies before it, so the patch is unchanged.
- No shipping method is listed for `women` yet; user decision: add a `women` ₹0 listing to "Standard Delivery" in saleor-setup.
