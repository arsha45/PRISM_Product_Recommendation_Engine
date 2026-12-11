# Phase 2: Catalogue load (catalog.csv → Saleor + Odoo + seeded stock)

| Item | Value |
|---|---|
| Version | 1.1, as run on .76 (decisions 2026-12-08) |
| Status | Loaded and verified on 2026-12-08: `verify` 20/20 ([`docs/runs/phase_2/phase_2_verify_20261208_224446.md`](../runs/phase_2/phase_2_verify_20261208_224446.md)). Warehouse: Odoo S010 / Saleor `prism-central-dc` |
| Date | 2026-12-08 |
| Work package | WP3 Loader (`docs/prd/architecture.md` §6, §14) |
| Runs on | The **.76 server** (Odoo 17 at `http://172.27.133.76:8069`, Saleor 3.23 at `http://172.27.133.76:8000/graphql/`), by a Claude Code session started from the handoff prompt in the Appendix |
| Input | `data/processed/catalog.csv` (20,766 rows) from Phase 1, re-generated on .76; `data/raw/livostyle/products.json` (image alt text only) |
| Outputs | Saleor: `women` channel, Women category tree, 3 product types, 10 `w-*` attributes, 2,938 products, 20,766 variants, 14,102 images. Odoo: 2,938 templates, 20,766 variants, seeded stock. `data/processed/id_map.csv`. Run reports in `reports/`. |
| Comes before | WP4 search index (reads `catalog.csv` + `id_map.csv` + Odoo stock) |
| Safety | Live systems. Nothing is written without `--apply`, and the user confirms each `--apply` step. The `online`, `social`, `outlet` and `fmcg` channels and their products are never changed. |

---

## 1. Goal

Put the women's catalogue into the shop so a shopper can open, for example, *Openwork Knit V-Neck Cover-Up with Side Slit* in the `women` channel, see its 3 colours, its photos and ₹2,599, and add an in-stock size to the cart.

```mermaid
flowchart LR
  CSV[("catalog.csv<br/>20,766 SKUs")] --> PLAN["0. plan<br/>(read-only, no writes)"]
  PLAN --> S1["1. saleor-setup<br/>channel, categories,<br/>types, attributes"]
  S1 --> S2["2. saleor-products<br/>products + variants<br/>+ women prices"]
  S2 --> S3["3. saleor-media<br/>download + upload<br/>14,102 images"]
  D17["D-17 patch live<br/>(user deploys + restarts Odoo)"] --> O1
  S2 --> O1["4. odoo-products<br/>templates, variants,<br/>attributes, prices"]
  O1 --> O2["5. odoo-stock<br/>random seed in the<br/>chosen warehouse"]
  O2 -->|"existing stock sync<br/>(every 2 min)"| SAL["Saleor stock"]
  S2 & O1 --> MAP[("id_map.csv")]
  SAL --> V["6. verify"]
  MAP --> V
```

Order matters (architecture §2.2, §6.1): Saleor variants must exist **before** Odoo stock is seeded, or the stock worker parks the stock as pending. The D-17 patch must be live **before** any Odoo product is created, or the `product_sync` cron lists the new SKUs in `online` and `social`.

### 1.1 Facts measured on the Phase 1 output (pinned snapshot)

| Fact | Value | Consequence |
|---|---|---|
| Products / variants / colourways | 2,938 / 20,766 / 6,186 | Expected counts in every check |
| Category paths | 74 distinct, all under `Apparel & Accessories >`; 90 tree nodes below the new root | Category tree = Women + 90 nodes |
| Category depth | 57 products sit on a 2-level path (`… > Shoes`, `… > Clothing`) | Products may sit on a non-leaf category |
| Product type split (by level-2 category) | Clothing 2,302 → `Women's Apparel`; Shoes 53 → `Women's Footwear`; Jewelry, Clothing Accessories, Handbags…, Handbag & Wallet Accessories 583 → `Women's Accessories` | 3 Saleor product types |
| Values that differ only by case or punctuation | colour 797 spellings → 709 slugs (84 groups, 13,355 rows, e.g. `Silver`/`SILVER`); size 85 → 80; pattern 106 → 94; silhouette 245 → 235; material 311 → 309; fit 28 → 26; length 24 → 23; closure 76 → 74; style 178 and season 18 unchanged | Merged to one value per slug (§4.3). No product has two variants that clash after merging. |
| Per-variant prices (after ₹ rounding) | 82 products; in every one the price depends on **size only** (57) or **colour only** (25) | Odoo `price_extra` on one attribute is always enough (§6.3) |
| Sparse Colour × Size grids | 102 products; Odoo's full grid would add 457 combinations that do not exist; largest grid 33 | Loader removes them (§6.2) |
| Images | 14,102 (1–8 per product); `images[0]` is always the featured image; 2,719 image alts end with a variant colour (`… in White`) | Upload all; assign colour-matched images to that colour's variants (§5.3) |
| Empty attributes | 3–217 products miss one of material, fit, style, pattern, length, silhouette, season, closure | Attribute is left unset on that product |
| Empty `product_type` | 3 products | Not used by the loader (the Saleor type comes from the category) |

---

## 2. Folder structure, running and logging

### 2.1 Folder structure

```
PRISM_Product_Recommendation/
├── .env                                 # on .76 only, never committed (see .env.example)
├── .env.example                         # names of the settings, no values
├── data/
│   ├── processed/
│   │   ├── catalog.csv                  # Phase 1 output (input here)
│   │   └── id_map.csv                   # output: one row per SKU (§7)
│   └── cache/images/                    # downloaded images, <sha1(url)>.<ext>, reused on re-runs
├── logs/loader/
│   └── loader_YYYYMMDD_HHMMSS.log
├── reports/
│   └── phase_2_<step>_YYYYMMDD_HHMMSS.md   # one per run: plan, counts, created/updated/unchanged, problems
├── config/shop_load.json                 # §3
├── main.py                              # `python main.py shop-load <step>` (src/cli/shop_load.py)
├── src/
│   ├── common/                          # settings.py (.env, `require`), report.py, files.py, keys.py, logging_setup.py
│   ├── clients/
│   │   ├── saleor_admin.py              # GraphQL client with the app token: retry/backoff, multipart upload
│   │   └── odoo_rpc.py                  # XML-RPC client (pattern: prism-sync odoo_xmlrpc.OdooClient)
│   └── shop_load/
│       ├── plan/
│       │   ├── model.py                 # the plan's data classes (categories, attributes, products, variants, images)
│       │   ├── build_plan.py            # PURE: catalog rows → the plan (values, products, prices, prune list, stock)
│       │   └── slugs.py                 # PURE: Saleor-compatible slugify + value merging
│       ├── saleor/
│       │   ├── read.py                  # shared Saleor reads (women products, prices, private metadata)
│       │   ├── setup.py                 # step 1
│       │   ├── products.py              # step 2
│       │   └── media.py                 # step 3
│       ├── odoo/
│       │   ├── products.py              # `odoo-prepare` and step 4
│       │   └── stock.py                 # step 5
│       ├── server_checks.py             # `server-checks` (§9)
│       ├── preview.py                   # `plan`: dry-run summary + baseline of the other channels
│       ├── id_map.py
│       └── verify.py                    # step 6
└── tests/shop_load/, tests/clients/     # unit tests of the pure modules + fake clients; no live calls
```

*Restructured 2026-12-11 (stage folders, `config/`, one entry point `main.py`); the steps and their behaviour are unchanged.*

`data/`, `logs/`, `reports/` and `.env` are not committed. The reports of the 2026-12-08 load and the channel baseline are kept in `docs/runs/phase_2/`.

### 2.2 Running

```bash
python main.py ingestion            # Phase 1 first; must exit 0
python main.py shop-load server-checks    # read-only: §9
python main.py shop-load plan             # read-only: what would change, warehouse candidates, slug clashes
python main.py shop-load saleor-setup     [--apply]
python main.py shop-load saleor-products  [--apply] [--pilot | --handles a,b | --limit N]
python main.py shop-load saleor-media     [--apply] [--pilot | --handles … | --limit N] [--workers 4]
python main.py shop-load odoo-prepare     [--apply] [--d17-confirmed]   # All / Women + the D-17 parameter
python main.py shop-load odoo-products    [--apply] [--d17-confirmed] [--pilot | --handles … | --limit N]
python main.py shop-load odoo-stock       [--apply] [--pilot | --handles … | --limit N]
python main.py shop-load verify           # read-only: every check in §8
pytest tests/shop_load tests/clients -q
```

- Without `--apply` a step is a **dry run**: it reads the live systems and reports what it would create, update or leave unchanged, and writes nothing.
- `--pilot` limits a step to the pilot products in the config (§3), which cover every edge case.
- Every step is **idempotent**: a second `--apply` run creates nothing and reports `0 created, N unchanged`.
- Exit code 0 when the step (or `verify`) succeeds, 1 otherwise.

### 2.3 Rollout on .76

1. Phase 1 on .76; its `catalog.csv` SHA-256 must equal the reference run: `903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824` (`attribute_schema.json`: `ee74d6950ff15f73e2bdf425761df86fa27d77ec94c3ce4aa3f41cb7cf180d57`). *Correction 2026-12-08: the draft gave `ea019d3d…50d5` here, which is the SHA-256 of `config/ingestion.json`, not of the schema. The .76 run produced `ee74d695…0d57`, the correct value (see `docs/runs/phase_2/phase_2_server_checks.md`).*
2. Server checks (§9) and `plan`. The user picks the warehouse (§6.4) and confirms the plan.
3. D-17 patch prepared; the user deploys it and restarts Odoo (§6.5).
4. Pilot: steps 1–5 with `--pilot`, then `verify --pilot`. The user looks at the pilot products in the storefront/dashboard and in Odoo.
5. Full run: steps 2–5 without `--pilot` (user confirms each). Then `verify` 30 minutes after `odoo-stock`.

### 2.4 Logging

| Where | Level | What |
|---|---|---|
| Console | INFO | Progress per chunk, created/updated/unchanged counts |
| `logs/loader/loader_<timestamp>.log` | DEBUG | Every API call (operation name, ids, timing, retries), never tokens, passwords or full payloads |
| `reports/phase_2_<step>_<timestamp>.md` | — | Step, mode (dry run / apply), source commit, `catalog.csv` SHA-256, counts, clashes, merges, errors, check results |

---

## 3. `config/shop_load.json`

```json
{
  "source_commit": "0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f",
  "catalog": "data/processed/catalog.csv",
  "products_json": "data/raw/livostyle/products.json",
  "id_map": "data/processed/id_map.csv",
  "image_cache": "data/cache/images",

  "saleor": {
    "channel": {"slug": "women", "name": "Women", "currency": "INR", "country": "IN"},
    "warehouse_slug": "",
    "shipping_zone": "",
    "category_root": {"name": "Women", "slug": "women"},
    "category_source_prefix": "Apparel & Accessories",
    "product_types": [
      {"slug": "womens-apparel",     "name": "Women's Apparel",     "level2": ["Clothing"]},
      {"slug": "womens-footwear",    "name": "Women's Footwear",    "level2": ["Shoes"]},
      {"slug": "womens-accessories", "name": "Women's Accessories", "level2": ["*"]}
    ],
    "variant_attributes": [
      {"slug": "w-colour", "name": "Colour", "column": "color"},
      {"slug": "w-size",   "name": "Size",   "column": "size"}
    ],
    "product_attributes": [
      {"slug": "w-material",   "name": "Material",   "column": "material"},
      {"slug": "w-fit",        "name": "Fit",        "column": "fit"},
      {"slug": "w-style",      "name": "Style",      "column": "style"},
      {"slug": "w-pattern",    "name": "Pattern",    "column": "pattern"},
      {"slug": "w-length",     "name": "Length",     "column": "length"},
      {"slug": "w-silhouette", "name": "Silhouette", "column": "silhouette"},
      {"slug": "w-season",     "name": "Season",     "column": "season"},
      {"slug": "w-closure",    "name": "Closure",    "column": "closure"}
    ],
    "size_order": ["XXS", "XS", "S", "M", "L", "XL", "XXL", "2XL", "XXXL", "3XL", "4XL", "5XL", "6XL"],
    "slug_clash_suffix": "-w",
    "product_chunk": 20,
    "media_workers": 4
  },

  "odoo": {
    "category_root": "All / Women",
    "variant_attributes": {"color": "W Colour", "size": "W Size"},
    "descriptive_attributes": {
      "material": "W Material", "fit": "W Fit", "style": "W Style", "pattern": "W Pattern",
      "length": "W Length", "silhouette": "W Silhouette", "season": "W Season", "closure": "W Closure"
    },
    "external_id_module": "prism_women",
    "warehouse_code": "",
    "exclude_param": "prism_sync.product_sync.exclude_categ_id",
    "template_chunk": 50
  },

  "stock": {"seed": 20261208, "zero_share": 0.15, "min_qty": 1, "max_qty": 12},

  "pilot_handles": [
    "openwork-v-neck-slit-cover-up",
    "2-button-denim-shorts-with-pockets-plus-size",
    "18k-gold-plated-stainless-steel-charm-necklace",
    "openwork-long-sleeve-sweater",
    "silver-satin-wide-leg-pants",
    "beast-fashion-faux-suede-point-toe-pumps",
    "adora-crochet-cover-up-tunic-top-2",
    "leopard-and-striped-trim-shirt-and-pants-set",
    "18k-gold-plated-zircon-letter-ring"
  ],

  "expected": {
    "products": 2938, "variants": 20766, "colourways": 6186, "images": 14102,
    "category_nodes": 90, "zero_stock_skus": 3159,
    "attribute_values": {"w-colour": 709, "w-size": 80, "w-material": 309, "w-fit": 26, "w-style": 178,
                         "w-pattern": 94, "w-length": 23, "w-silhouette": 235, "w-season": 18, "w-closure": 74}
  }
}
```

- `saleor.warehouse_slug`, `saleor.shipping_zone` and `odoo.warehouse_code` start **empty**. The `plan` step lists the existing ones and the user chooses (decision: reuse existing, §6.4). Steps 1 and 5 refuse to run while they are empty.
- `attribute_values` are the counts with a Django-style `slugify(unidecode(name))`. If Saleor's own slug function gives a different count, the `plan` report shows it and the config is updated before `--apply`.
- Pilot products and what each covers: the §6 spot-check product (3 colourways, One Size); price by size; price by colour; sparse grid (Odoo prune); upper-case colour `SILVER` (merge); numeric shoe sizes and a 2-level category; missing metafields; empty `product_type`; 25 colours.

**Secrets** go in `.env` on .76 (names in `.env.example`): `SALEOR_GRAPHQL_URL`, `SALEOR_APP_TOKEN`, `ODOO_URL`, `ODOO_DB`, `ODOO_USER`, `ODOO_API_KEY`, and optionally `ODOO_RO_DSN` (read-only SQL for `verify`). The Saleor app needs `MANAGE_PRODUCTS`, `MANAGE_PRODUCT_TYPES_AND_ATTRIBUTES`, `MANAGE_CHANNELS`, `MANAGE_SHIPPING`. The Odoo user needs product, inventory and warehouse rights.

---

## 4. Saleor setup (step 1: `saleor-setup`)

Everything is looked up by slug first and created only if missing. Nothing existing is renamed or deleted.

### 4.1 Channel, warehouse, shipping zone

| Object | Rule |
|---|---|
| Channel | Create `women` (INR, default country IN) if missing. |
| Warehouse | **Reuse** the Saleor warehouse chosen in the config. Its `externalReference` must equal the chosen Odoo warehouse code (that is how the stock worker links them; `prism_sync/handlers/warehouses.py`). If it does not, stop and report: linking is done with prism-sync's `scripts/try_ingress.py link-warehouses`, not by the loader. |
| Channel ↔ warehouse | Add the warehouse to the `women` channel (additive; its other channels stay). |
| Shipping zone | **Reuse** the chosen zone; add the `women` channel to it (additive). The zone must include the warehouse. |

These three changes touch shared objects. The dry run lists them, and the user confirms them separately.

### 4.2 Categories and product types

- Category tree: root **Women** (slug `women`), then each dataset `category_path` with the `Apparel & Accessories` prefix removed, e.g. `Women → Clothing → Swimwear → One-Piece Swimsuits`. 90 nodes below the root. Category slugs: `women-` + slug of the path below the root, so they can never clash with the live Electronics/Apparel/FMCG trees.
- Product types `Women's Apparel`, `Women's Footwear`, `Women's Accessories` (from the level-2 category, config `product_types`). All three: `hasVariants` true, variant selection attributes `w-colour`, `w-size`; product attributes `w-material` … `w-closure`.

### 4.3 Attributes and values (the merge rule)

- 10 new attributes (config): input type `DROPDOWN`, `filterableInStorefront` true, `visibleInStorefront` true. They are separate from the shared `colour`/`size` attributes.
- Values: for each attribute, group the non-empty dataset values by slug. **One Saleor value per slug, named with the most frequent spelling in the catalogue** (ties: first in sorted order). Example: `Silver` (483 rows) and `SILVER` (4 rows) become one value `Silver`. Every original spelling maps to that value. `catalog.csv` and the search index keep the original text.
- `w-size` values are sorted: the `size_order` list first (case-insensitive), then numeric sizes ascending (`4`, `4.5`, `5` …), then everything else alphabetically.
- The merge map (original spelling → value) is written to the `plan` report, so every merge is visible.

---

## 5. Saleor products and images

### 5.1 Products and variants (step 2: `saleor-products`)

| Field | Value |
|---|---|
| Product key | `externalReference` = `product_id`. Existing products are found by it and updated only if their content hash (stored in private metadata `prism.content_hash`) differs. |
| Name / slug | `title` / `handle`. If the slug already belongs to a product with a different `externalReference`, use `<handle>-w`, record it in the id map and list it in the report (decision 2026-12-08). |
| Description | `description` as EditorJS JSON: one `paragraph` block per blank-line-separated paragraph, text HTML-escaped. No `time` field, so the JSON (and the hash) is stable. |
| Category / type | §4.2 |
| Product attributes | The merged value per §4.3; unset when the dataset value is empty |
| Metadata | `source_commit`, `source_handle`, `source_url` (public); `prism.content_hash` (private) |
| Channel listing | `women` only: published, visible in listings, available for purchase |
| Variant | `sku` = SKU, `externalReference` = SKU, name `<color> / <size>` as written, `trackInventory` true, attributes `w-colour`/`w-size` (merged values), channel listing `women` at `price_inr` |

API: `productBulkCreate` with variants and channel listings, about 20 products per call (`product_chunk`), with the retry and backoff of `PRISM_GROCERY_VOICE_POC/scripts/saleor_image_upload.py`. If 3.23's bulk limits are lower (checked in §9), lower the chunk or fall back to single mutations. Per-item errors are logged and reported; the run continues and exits 1 at the end.

### 5.2 Images (step 3: `saleor-media`)

- Source: `image_urls` in catalogue order (featured first); alt text from `products.json` (`images[].alt`), joined by `product_id` and URL.
- Each URL is downloaded once into `data/cache/images/` (by SHA-1 of the URL) and then uploaded with `productMediaCreate` (GraphQL multipart, as in `saleor_image_upload.py`). The shop does not depend on the source CDN.
- Idempotence: after a product's uploads succeed, private metadata `prism.media` stores `{source_url: media_id}`. A re-run skips URLs already in it and uploads only missing ones.
- A failed download or upload is retried (4 attempts, exponential backoff), then reported; the product is left with the images that worked and is retried on the next run.

### 5.3 Colour images

If an image's alt text ends with ` in <colour>` (case-insensitive) for one of the product's colours, the image is also assigned to every variant of that colour (`variantMediaAssign`), so the product page shows the right photos when the shopper picks the colour. Other images stay product-level only. On the snapshot this matches 2,719 of 14,102 images and covers every colour for 1,520 products.

---

## 6. Odoo products and stock

### 6.1 Template (step 4: `odoo-products`)

| Field | Value |
|---|---|
| Key | External id `prism_women.tmpl_<product_id>` (`ir.model.data`), created with the template. Re-runs find the template by it. |
| `name` | `title` |
| `categ_id` | `All / Women / <category path below Apparel & Accessories>` (created if missing). `All / Women` is the D-17 exclusion root. |
| `list_price` | Lowest `price_inr` of the product's variants |
| `description_sale` | `description` |
| `detailed_type` / `sale_ok` | `product` (storable, so stock can be seeded) / true |
| Variant attribute lines | `W Colour`, `W Size` (`create_variant = always`), values per §4.3 merge rule (same names as in Saleor) |
| Descriptive attribute lines | `W Material` … `W Closure` (`create_variant = no_variant`), one value each, skipped when empty |

### 6.2 Variants

1. Odoo creates every Colour × Size combination when the template is created.
2. The loader reads the template's variants, maps each to its (colour, size) through `product_template_attribute_value_ids`, and **unlinks** combinations that are not in the catalogue (457 on the snapshot). If an unlink is refused, it archives the variant instead and reports it.
3. It sets `default_code` = SKU on each remaining variant.
4. Check: active variants per template = catalogue variants; total = 20,766.
5. A re-run never rewrites the attribute lines of an existing template unless the catalogue changed (writing them makes Odoo re-create pruned combinations; prune again if so).

### 6.3 Per-variant prices

For the 82 products whose price varies: find the attribute that decides the price (size for 57, colour for 25; `plan/build_plan.py` computes it), then set `price_extra` = `price_inr − list_price` on that template's `product.template.attribute.value` records. Then read back `lst_price` of every variant; it must equal `price_inr`. Any mismatch fails the step.

### 6.4 Stock seeding (step 5: `odoo-stock`)

- Warehouse: **an existing Odoo warehouse chosen by the user** at the `plan` step (decision 2026-12-08, OQ-03); stock goes into its main stock location (`lot_stock_id`). The Saleor warehouse with the matching `externalReference` must be in the `women` channel (§4.1).
- Quantity per SKU, independent of run order: `rng = random.Random(f"{seed}:{sku}")`; `qty = 0 if rng.random() < zero_share else rng.randint(min_qty, max_qty)`. With seed `20261208`: 3,159 SKUs get 0 (15.2%), the rest 1–12.
- Applied as an inventory adjustment: `stock.quant` with `inventory_quantity`, then `action_apply_inventory`, in chunks. A re-run sets the same quantity again only where the current quantity differs.
- Runs only after `saleor-products` finished for the same SKUs (it checks the id map).
- The `stock_sync` cron (every 2 minutes) and the prism-sync stock worker carry the stock to Saleor; the loader does not write Saleor stock.

### 6.5 D-17: keep `product_sync` away from the women catalogue

`prism_saleor_connector/models/product_sync.py` (cron every 10 min) emits every product changed since its watermark and lists it in `online`, `social` and `outlet` (L40-45, L67-71 on `develop`). The patch:

```python
exclude_categ = int(config_param.get_param("prism_sync.product_sync.exclude_categ_id") or 0)
domain = ["|", ("write_date", ">=", lookback), ("product_tmpl_id.write_date", ">=", lookback)]
if exclude_categ:
    domain = ["&", "!", ("product_tmpl_id.categ_id", "child_of", exclude_categ)] + domain
```

- Unset parameter = today's behaviour, so the patch is safe to deploy before the category exists.
- The unit test must prove that a variant under `All / Women` (or any child) is skipped and every other variant is still emitted.
- Steps: the .76 session writes the patch **in a separate clone or `git worktree` of prism-sync** on a branch `feature/d17-women-exclusion` (never switch branches in the checkout the prism-sync daemons run from), adds a unit test, and shows the diff. **The user** copies it into the deployed addon (`/opt/odoo17/custom-addons`) and restarts Odoo. The loader then creates `All / Women` and sets the parameter to its id.
- `odoo-products --apply` refuses to run unless the parameter is set to the `All / Women` id **and** the user has confirmed the restart (`--d17-confirmed`).
- `stock_sync` is not changed: women stock must flow.

**Superseded after the load (2026-12-08).** prism-sync `main` commit `c238cdc` turns the skip into a sync: with
`prism_sync.product_sync.women_categ_id` set to the `All / Women` id (22 on .76), products under it are emitted with
banner `women`, the `women` channel only, their `W *` attributes and `product_ref` (the Saleor product's
`externalReference`: the loader's `product_id`, or `odoo-tmpl-<id>` for products created in Odoo later). The
prism-sync product handler builds them like the loader (product type by first category level, category by path
slug, `w-*` values, created when missing) and dead-letters any women payload with another channel. Known SKUs get
name and price updates only; archived SKUs leave the `women` listing. `exclude_categ_id` stays set (the loader's
`odoo-products --apply` checks it) and only applies while `women_categ_id` is unset.

---

## 7. ID map (`data/processed/id_map.csv`)

One row per SKU, written by steps 2 and 4 (upserted, sorted by SKU):

`sku, product_id, colourway_key, saleor_product_id, saleor_variant_id, saleor_slug, odoo_template_id, odoo_product_id, loaded_at, source_commit`

`colourway_key` = `product_id` + `--` + lower-cased colour (as in architecture §6.4). WP4 loads this file into `search.id_map` when the `PRISM_Product_Search` database exists.

---

## 8. Checks (`verify`, and at the end of each `--apply` step for its part)

| Check | Rule |
|---|---|
| Saleor counts | Products with a women `externalReference` = 2,938; variants = 20,766; every catalogue SKU found exactly once |
| Saleor structure | 90 categories under Women; 3 product types; 10 attributes with the expected value counts (config) |
| Saleor prices | Every variant's `women` price = `price_inr` |
| Saleor channels | Every women product is listed in `women` only |
| Images | Media per product = number of `image_urls`; colour images assigned per §5.3 |
| Odoo counts | Templates under `All / Women` = 2,938; active variants = 20,766; `default_code` set on all, unique |
| Odoo prices | `lst_price` = `price_inr` for every variant |
| Stock seeded | Quantity per SKU in the chosen warehouse = the seeded value; 3,159 zeros |
| Stock reached Saleor | 30 min after seeding: `quantityAvailable` in Saleor = Odoo free quantity for a random sample of 200 SKUs |
| Other channels untouched | Product counts of `online`, `social`, `outlet`, `fmcg` equal the counts recorded by `plan` before the load; no `prism_sync_outbox` product row for a women SKU since the load started (read-only SQL). **Changed for D-20 (2026-12-10):** women products now enter the outbox on purpose, so `verify` checks instead that every women row (a loader SKU or banner `women`) lists only the `women` channel and that no other row lists `women` |
| ID map | 20,766 rows, every id filled, SKU unique |
| Idempotent | A second `--apply` of steps 1–5 reports 0 created and 0 updated |
| Spot check | `openwork-v-neck-slit-cover-up`: 3 colours, `One Size`, ₹2,599 in Saleor and Odoo, 8 images |

---

## 9. Server checks before loading (run first on .76; Appendix F of the architecture doc)

Report each in `docs/runs/phase_2/phase_2_server_checks.md`. Read-only.

| # | Check |
|---|---|
| 1 | Disk for about 14.1k images in Saleor media: sample 50 image URLs (HEAD `Content-Length`) and estimate the total; free disk on the Saleor media volume |
| 2 | Live `product_sync.py` in `/opt/odoo17/custom-addons` matches `develop` (domain at L40-45) |
| 3 | Odoo: `group_product_variant` enabled; `workers` and `limit_time_real`; the integration user's rights |
| 4 | Odoo warehouses (code, name) and Saleor warehouses (slug, `externalReference`, channels, shipping zones), for the user's choice |
| 5 | Saleor app token permissions (`app { permissions }`); `productBulkCreate` limits on 3.23; upload size limit for `productMediaCreate` |
| 6 | prism-sync stock worker and `stock_sync` cron running; warehouse links in place |
| 7 | Outbound HTTPS to `cdn.shopify.com` |
| 8 | Saleor slugs already taken by the 2,938 handles (expected clashes for `-w`) |
| 9 | Baseline product counts per channel (for the "untouched" check) |

---

## 10. Decisions (2026-12-08)

| Question | Decision |
|---|---|
| Where it runs | On the .76 server, by a Claude Code session started from the handoff prompt; credentials stay on .76 |
| Warehouse and shipping zone (OQ-03) | Reuse an existing Odoo warehouse, Saleor warehouse and shipping zone; the user picks them at the `plan` step |
| Saleor structure | The loader creates the `women` channel, the Women category tree, 3 product types and the `w-*` attributes |
| Values that differ only by case or punctuation | One Saleor value per slug, named with the most frequent spelling; source text unchanged in `catalog.csv` |
| D-17 | The .76 session writes the patch on a branch; the user deploys it and restarts Odoo; the Odoo load is blocked until then |
| Slug clash with an existing product | `<handle>-w`, recorded and reported |
| Dataset (OQ-01), FX (OQ-02) | Settled: dataset accepted for the demo; FX 88 |
| Git | Feature branch; commit only when asked; never push |
| Warehouse (chosen at `plan`) | Odoo S010, linked to Saleor `prism-central-dc` (added to the `women` channel); shipping zone India, "Standard Delivery" listed in `women` at ₹0 |
| `women` channel and taxes | Channel settings copied from `online`; the 3 product types use tax class "India GST (included in price)" |
| D-17 rollout | The user deployed the patch and restarted Odoo; `odoo-prepare --apply --d17-confirmed` created `All / Women` (id 22) and set the parameter. prism-sync was not paused |
| Clients | `saleor_client.py` (now `src/clients/saleor_admin.py`) written for this repo (`requests` added to `requirements.txt`); Odoo over XML-RPC with an API key, including the outbox check |

### 10.1 Points proposed in the draft (all implemented as proposed)

| # | Proposal | Alternative |
|---|---|---|
| P-1 | Odoo uses **separate** attributes `W Colour`, `W Size`, `W Material` … (like Saleor's `w-*`) | Reuse the existing Odoo `Colour`/`Size` attributes (adds ~790 values to shared lists) |
| P-2 | The same merge rule (§4.3) applies to Odoo value names, so Odoo and Saleor show the same names | Odoo keeps every spelling as written |
| P-3 | Colour-matched images are assigned to their variants (§5.3) | Product-level images only |
| P-4 | The id map is a CSV in Phase 2; WP4 loads it into `PRISM_Product_Search` | Create `PRISM_Product_Search` and the table now |
| P-5 | Seed formula per SKU (§6.4), seed `20261208` | Any other seed or distribution |
| P-6 | Women order routing (`deploy/order-worker` channel map → Odoo sales team) is **out of scope** here | Include it in Phase 2 |

P-6 was done afterwards, with the women storefront: `women` → team 1, pricelist 1 in prism-sync's `deploy/order-worker.json` (see the README).

---

## Appendix. Handoff prompt (paste into Claude Code on the .76 server)

*Kept as it was used. Its paths and commands predate the 2026-12-11 restructure; the current ones are in §2.*

> You are working on the .76 server. Implement and run **Phase 2: Catalogue load** as specified in `docs/phase_2.md` of the PRISM_Product_Recommendation repo.
>
> **Setup**
> 1. Clone `git@github.com:arsha45/PRISM_Product_Recommendation_Engine.git` (or `git fetch` if present) and check out branch `feature/phase-2-loader-spec`, which contains `docs/phase_2.md`. Create a working branch `feature/phase-2-loader` from it.
> 2. Create `.venv`, `pip install -r requirements.txt`. Get the snapshot as the README says: copy `data/products.json`, `collections.json` and `stats.json` from the pinned commit `0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f` into `data/raw/livostyle/` (not `thumbnails/`), check their SHA-256 against the README, and write `data/raw/livostyle/SOURCE.md` as the README describes. Run `python3 -m src.catalog.pipeline` and `pytest tests/catalog -q`; both must pass, and `catalog.csv` must have the SHA-256 given in `phase_2.md` §2.3.
> 3. Create `.env` from `.env.example` with the Saleor app token and Odoo integration user. Ask me for any value you cannot find; never print secrets, never commit `.env`.
>
> **Build** `src/loader/` and `tests/loader/` as in `phase_2.md` §2–§8. Reuse `src/common/`. Base the Saleor client on `PRISM_GROCERY_VOICE_POC/scripts/saleor_image_upload.py` (retry, backoff, multipart upload) and the Odoo client on prism-sync's `prism_sync/odoo_xmlrpc.py` (`OdooClient`); if either file is not on this server, ask me for a copy. Keep the planning logic pure and unit-tested with fake clients. Plain Python (+ pandas); no AI calls; no change to the catalogue values except the merge rule in §4.3.
>
> **Run, in this order, stopping for my confirmation at every ⏸:**
> 1. Server checks (§9) → `reports/phase_2_server_checks.md`. ⏸ Show me the warehouse/zone candidates and any blocker.
> 2. `run plan` (dry run). ⏸ I choose the warehouse and zone; you put them in the config and re-run `plan`.
> 3. D-17 (§6.5): write the patch in a separate clone or worktree of prism-sync (never switch branches in the checkout the prism-sync daemons run from), add a test, show me the diff. ⏸ I deploy it and restart Odoo.
> 4. Pilot: `saleor-setup`, `saleor-products`, `saleor-media`, `odoo-products`, `odoo-stock`, each first without `--apply`, then with `--apply --pilot`. ⏸ before each `--apply`. Then `verify --pilot`. ⏸ I check the pilot products.
> 5. Full run of steps 2–5 with `--apply`. ⏸ before each. Re-run each once to prove idempotence. `verify` 30 minutes after `odoo-stock`.
>
> **Rules**
> - Live systems: never write without `--apply` and my go-ahead. Never change the `online`, `social`, `outlet` or `fmcg` channels, their products, or shared attributes; additions to the reused warehouse and shipping zone are listed in the dry run first.
> - Do not restart Odoo, Saleor or prism-sync daemons; do not change webhooks or shared databases. Ask me.
> - If something in `phase_2.md` is unclear or wrong for this server (for example a 3.23 API limit, an Odoo behaviour), stop and ask with concrete options; do not guess. Points P-1…P-6 in §10.1 are proposals — use them unless I say otherwise.
> - Work on the feature branch; commit only when I ask; never push.
> - At the end, report: counts per check in §8, slug clashes (`-w`), merges, images uploaded, stock zeros, time per step, and anything that failed.
