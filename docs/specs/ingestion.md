# Phase 1: Dataset load (open JSON catalogue in → one row per SKU + attribute schema out)

| Item | Value |
|---|---|
| Version | 3.0 (replaces the Magento CSV preprocessing spec, v2.3; decisions 2026-12-08) |
| Date | 2026-12-08 |
| Source | [Livostyle Women's Fashion Catalog — Open Data](https://github.com/arturayupov/womens-fashion-catalog-open-data), MIT licence, **pinned to commit `0ce98ce`** (synced 2026-10-18) |
| Input | `data/raw/livostyle/products.json` (2,938 products, 20,766 variants) |
| Outputs | `data/processed/catalog.csv` (one row per SKU, 20,766 rows) and `data/processed/attribute_schema.json` (filter schema) |
| Comes before | WP3: loading into Odoo and Saleor (`docs/prd/architecture.md` §6) |
| No cleaning, no AI | The dataset is already clean and attribute-rich. This phase only **flattens** it, converts prices to INR and generates the filter schema. There is no row deletion, no value fixing and no AI enrichment. |

---

## 1. Goal

The Magento CSV preprocessing is dropped. The new source is already clean:

| Fact (measured on the pinned snapshot) | Value |
|---|---|
| Products / variants (SKUs) | 2,938 / 20,766. All product ids, handles and SKUs are unique. |
| Colourways (product + colour) | 6,186. 1,074 products come in more than one colour. |
| Variant options | Always `Color` and `Size` |
| Scope | All products: 2,302 clothing, 325 jewellery, 239 clothing accessories, 53 shoes, 19 bags |
| Text | Every product has a plain-text description (median 634 characters) and an `ai_summary`. 15–20 tags per product after the 3 dropped tags (measured after implementation; this line said 10 before). |
| Attributes (metafields, ~99% filled) | material, fit, style, pattern, length, silhouette, season, closure, best_for, care |
| Images | 14,102 image URLs (Shopify CDN), 1–6 per product, plus a featured image |
| Prices | USD, $8.99–$498.99 per variant (median $43.99). 86 products have different prices per variant. |
| Stock | Only an `in_stock` flag per variant. **Not used:** Odoo stock is seeded at random (§6.5 of the architecture doc). |

So Phase 1 turns the nested JSON into the flat file the later stages read, and builds the attribute schema the chatbot uses for filters.

```mermaid
flowchart LR
  RAW[("products.json<br/>2,938 products")] --> F["1. Flatten<br/>one row per SKU<br/>(config.json)"]
  F --> P["2. Add ₹ price<br/>USD × FX"]
  P --> OUT[("catalog.csv<br/>20,766 rows")]
  OUT --> S["3. Generate<br/>attribute schema"]
  S --> SCH[("attribute_schema.json")]
  OUT --> NEXT["WP3<br/>Odoo + Saleor load"]
  SCH --> NEXT2["Search index<br/>and chatbot filters"]
```

---

## 2. Folder structure, running and logging

### 2.1 Folder structure

Folder names describe what the code does, not which phase it belongs to. *Restructured 2026-12-11: one folder per stage (`src/ingestion/`), config in `config/`, one entry point `main.py`.*

```
PRISM_Product_Recommendation/
├── data/
│   ├── raw/
│   │   └── livostyle/                   # pinned snapshot, never edited
│   │       ├── products.json
│   │       ├── collections.json         # kept for reference, not used in v1
│   │       ├── stats.json
│   │       └── SOURCE.md                # repo URL, commit hash, sync date, licence
│   └── processed/
│       ├── catalog.csv                  # output 1: one row per SKU (§4)
│       └── attribute_schema.json        # output 2: filter schema (§5)
├── docs/
├── logs/
│   └── catalog/
│       ├── pipeline_YYYYMMDD_HHMMSS.log
│       └── run_summary_YYYYMMDD_HHMMSS.json
├── config/
│   └── ingestion.json                   # column mapping, FX, schema settings (§3)
├── main.py                              # `python main.py ingestion` (src/cli/ingestion.py)
├── src/
│   ├── common/                          # logging_setup.py, files.py (CSV + SHA-256), shared by every stage
│   └── ingestion/
│       ├── flatten.py                   # products.json → rows (§4)
│       ├── attribute_schema.py          # rows → attribute_schema.json (§5), logic from the old csv_schema_generator.py
│       ├── checks.py                    # the §6 checks
│       └── pipeline.py                  # flatten → write CSV → schema → checks
├── tests/
│   └── ingestion/
│       ├── test_flatten.py
│       ├── test_attribute_schema.py
│       └── test_pipeline.py             # runs the pipeline on the snapshot and checks §6
├── requirements.txt                     # pandas, pytest
└── README.md
```

Rules:
- **`data/raw` is read-only.** The snapshot is copied once from the pinned commit. To refresh it, copy a newer commit on purpose and update `SOURCE.md` and the expected counts in the config.
- **`data/`, `logs/` and `*.csv` are not committed.**
- Thumbnails (`thumbnails/`, 126 MB) are **not** copied. The loader uploads full images from the CDN URLs to Saleor (architecture §6.2).

### 2.2 Running

```bash
cd PRISM_Product_Recommendation
pip install -r requirements.txt
python main.py ingestion \
    --input      data/raw/livostyle/products.json \
    --config     config/ingestion.json \
    --output-dir data/processed \
    [--verbose]        # DEBUG lines on the console too
pytest tests/ingestion -q
python main.py ingestion schema --csv data/processed/catalog.csv   # only re-generate the schema
```

The exit code is 0 when every check in §6 passes and 1 otherwise.

### 2.3 Logging

| Where | Level | What |
|---|---|---|
| Console | INFO | Progress lines |
| `logs/catalog/pipeline_<timestamp>.log` | DEBUG | Everything |
| `logs/catalog/run_summary_<timestamp>.json` | — | Source commit, SHA-256 of input and config, FX rate, products and rows out, schema column types, check results |

No full rows and no secrets in logs.

---

## 3. `config.json`

```json
{
  "source": {
    "repo": "https://github.com/arturayupov/womens-fashion-catalog-open-data",
    "commit": "0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f",
    "synced_at": "2026-10-18T06:02:35Z"
  },
  "output_schema": [
    {"name": "product_id",    "path": "id"},
    {"name": "handle",        "path": "handle"},
    {"name": "sku",           "path": "variant.sku"},
    {"name": "title",         "path": "title"},
    {"name": "product_type",  "path": "product_type"},
    {"name": "category",      "path": "category.name"},
    {"name": "category_path", "path": "category.full_path"},
    {"name": "color",         "path": "variant.options.Color"},
    {"name": "size",          "path": "variant.options.Size"},
    {"name": "price_usd",     "path": "variant.price_usd"},
    {"name": "price_inr",     "transform": "usd_to_inr"},
    {"name": "material",      "path": "metafields.material"},
    {"name": "fit",           "path": "metafields.fit"},
    {"name": "style",         "path": "metafields.style"},
    {"name": "pattern",       "path": "metafields.pattern"},
    {"name": "length",        "path": "metafields.length"},
    {"name": "silhouette",    "path": "metafields.silhouette"},
    {"name": "season",        "path": "metafields.season"},
    {"name": "closure",       "path": "metafields.closure"},
    {"name": "best_for",      "path": "metafields.best_for"},
    {"name": "care",          "path": "metafields.care"},
    {"name": "rating",        "path": "reviews.rating"},
    {"name": "review_count",  "path": "reviews.count"},
    {"name": "tags",          "path": "tags",        "transform": "join_tags"},
    {"name": "description",   "path": "description"},
    {"name": "ai_summary",    "path": "metafields.ai_summary"},
    {"name": "image_url",     "path": "featured_image_url"},
    {"name": "image_urls",    "path": "images[].url", "transform": "join_pipe"},
    {"name": "source_url",    "path": "url"},
    {"name": "created_at",    "path": "created_at"},
    {"name": "updated_at",    "path": "updated_at"}
  ],
  "fx_usd_inr": 88,
  "drop_tags": ["Ship From Overseas", "Ship from USA", "livo-video"],
  "schema": {
    "enum_max_unique_values": 800,
    "document_columns": ["title", "description", "ai_summary", "tags", "care"],
    "skip_columns": ["product_id", "handle", "sku", "category_path", "price_usd",
                     "image_url", "image_urls", "source_url", "created_at", "updated_at"]
  },
  "expected": {"products": 2938, "rows": 20766,
               "required_columns": ["product_id", "sku", "title", "color", "size", "price_inr", "image_url"],
               "schema": {"price_inr": {"type": "number_range"}, "color": {"type": "enum", "distinct": 716}, "…": "…"},
               "spot_check": {"handle": "openwork-v-neck-slit-cover-up", "colourways": 3,
                              "sizes": ["One Size"], "price_usd": "28.99", "price_inr": "2599"}}
}
```

- Only the columns listed in `output_schema` reach the CSV, in that order. `variant.*` paths read from the current variant; all other paths read from the product.
- **`fx_usd_inr` = 88 is a placeholder** until the client confirms the rate (architecture OQ-02).
- `expected` holds every value the §6 checks compare against (counts, required columns, the §5 schema table, the spot check), so a snapshot refresh only edits the config.

---

## 4. Flatten (output 1: `catalog.csv`)

One row per variant: 2,938 products → **20,766 rows**. Every product field is repeated on each of its variant rows.

| Transform | Rule | Example |
|---|---|---|
| `usd_to_inr` | `price_inr = ceil(price_usd × fx / 100) × 100 − 1`, per variant | at FX 88: $8.99 → ₹799; $28.99 → ₹2,599; $49.99 → ₹4,399; $498.99 → ₹43,999 |
| `join_tags` | Drop the tags in `drop_tags` (every product has one of the two shipping tags; `livo-video` is on 200 products), then join with `; ` | `beach; boho; casual; v-neck; …` |
| `join_pipe` | Join the list with `|` | `https://…/a.webp|https://…/b.webp` |

Nothing else changes. Values keep their original spelling and case (for example `BLACK`, `onesize`, `Full-length`), and missing metafields stay empty. The schema step lower-cases filter values (§5), so case differences don't matter for filters.

---

## 5. Attribute schema (output 2: `attribute_schema.json`)

This step reuses the logic of the old `poc1_virtual_shopping_bot/scripts/pipeline/csv_schema_generator.py`, with the settings moved from `.env` into `config.json`:
- `document_columns` and `skip_columns` are left out of the schema.
- Every other column is typed from its values:
  - only numbers → `number_range` (operators `$eq $lt $gt $gte $lte`);
  - only dates → `date`;
  - text with at most `enum_max_unique_values` distinct **lower-cased** values → `enum` with the sorted value list. Numeric-looking values in a text column (ring and shoe sizes such as `7` or `8.5`) **stay in the list**; the old script dropped them, which made those sizes impossible to filter (decision 2026-12-08);
  - otherwise → `string` (free text).

Result on the pinned snapshot:

| Column | Type | Distinct values |
|---|---|---|
| `price_inr`, `rating`, `review_count` | number_range | — |
| `color` | enum | 716 |
| `material` | enum | 311 |
| `product_type` | enum | 270 |
| `silhouette` | enum | 237 |
| `style` | enum | 178 |
| `pattern` | enum | 95 |
| `closure` | enum | 76 |
| `category` | enum | 72 |
| `size` | enum | 82 (the old logic gave 63 by dropping 19 numeric sizes on 1,903 rows) |
| `fit` | enum | 27 |
| `length` | enum | 24 |
| `season` | enum | 18 |
| `best_for` | string | 903 |

**Why the threshold is 800 and not the old default of 50.** At 50, `color`, `size`, `product_type` and `category` would all become free text, and the chatbot could not filter on them. At 800, every useful column is an enum, and only `best_for` stays free text. The old catalogue's schema also listed hundreds of colours, so it ran with a high threshold too. The value lists add about 2,100 values (roughly 8–10k tokens) to the chatbot's tool schema, which is cached (architecture §8.4).

How the chatbot uses it (architecture §8.4): the schema becomes the `search_products` tool schema. The LLM copies values that the shopper actually said, such as `"color": ["black"]`, `"size": ["m"]` or `"price_inr": {"$lte": 3000}`. The server checks every value against the schema.

---

## 6. Checks (run at the end of every run)

| Check | Rule |
|---|---|
| Counts | products = 2,938 and rows = 20,766 (from `expected`) |
| Row balance | rows = sum of variants across all products |
| Unique keys | `sku` unique; (`product_id`, `color`, `size`) unique |
| Prices | `price_inr` > 0 on every row and ends in 99 |
| Required fields | `product_id`, `sku`, `title`, `color`, `size`, `price_inr`, `image_url` never empty |
| Schema | Column types and distinct counts match §5 |
| Repeatable | Same input + config → same output SHA-256 |
| Spot check | Product `openwork-v-neck-slit-cover-up`: 3 colourways, `One Size`, $28.99 → ₹2,599 |

---

## 7. Decisions (2026-12-08)

| Question | Decision |
|---|---|
| Source data | Use the open Livostyle dataset instead of the Magento CSV. Drop all preprocessing. |
| Refresh | Pin one snapshot (commit `0ce98ce`). Re-pull manually only. |
| Scope | All 2,938 products (clothing, jewellery, accessories, shoes, bags). |
| Currency | Convert USD → INR with a configurable FX rate and retail rounding (the women channel stays INR). |
| AI enrichment | None. The dataset's own attributes and text are used as they are. |
| Colour and size filters | Use the old schema-generator logic (lower-cased enums from the data), but keep numeric sizes in the enum list (82 size values, not 63). No hand-written colour-family or size maps. |
| Stock | Fully random seed in Odoo. The `in_stock` flag is ignored. |
| Old code | `src/preprocessing/` and `tests/preprocessing/` deleted. |

---

## Appendix. Handoff prompt

*Kept as it was used. Its paths and commands predate the 2026-12-11 restructure; the current ones are in §2.*

> Implement **Phase 1: Dataset load** as specified in `docs/phase_1.md`.
> 1. Copy `data/products.json`, `data/collections.json` and `data/stats.json` from
>    `https://github.com/arturayupov/womens-fashion-catalog-open-data` at commit
>    `0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f` into `data/raw/livostyle/`. Write `SOURCE.md` with the URL,
>    commit, sync date and MIT licence. Do not copy `thumbnails/`.
> 2. Build `src/catalog/` (config, `flatten.py`, `schema_generator.py`, `pipeline.py`) and `tests/catalog/`
>    as in §2–§6. Reuse `src/common/logger_config.py` and `csv_io.py`. Base `schema_generator.py` on
>    `poc1_virtual_shopping_bot/scripts/pipeline/csv_schema_generator.py`, with settings read from
>    `config.json` instead of `.env`.
> 3. Plain Python + pandas. No database, no AI calls, no value cleaning beyond §4.
> 4. Run the pipeline and the tests; every check in §6 must pass. Report the counts and the schema table.
> 5. Work on a feature branch; commit only when asked; never push.
