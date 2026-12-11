# WP4: Search index (catalogue + shop + stock → `PRISM_Product_Search`)

| Item | Value |
|---|---|
| Version | 0.1, draft for review (decisions 2026-12-10) |
| Status | In progress on branch `feature/wp4-index`: `checks`, `init-db`, `load-id-map` done (2026-12-10); test queries approved; `model-test` done and **EmbeddingGemma 2** chosen (2026-12-11, §7.3); `build` done: version 2 built, all §9 checks pass, 0 re-embedded, **not live** (2026-12-11, `reports/wp4_build_20261211_132425.md`; version 1 failed only the old smoke query and is kept). `swap --version 2` done: **version 2 is live** (2026-12-11, user's OK; stock refreshed first, 0 changes; `reports/wp4_swap_20261211_133211.md`). Next: `stock`, `shop-sync`, `query`, `verify`, `watch`. |
| Date | 2026-12-10 |
| Work package | WP4 Index (`prd_architecture.md` §7, §14; requirements in `docs/prd_requirements.md` v2) |
| Runs on | **Development: 172.27.133.26** (this machine), PostgreSQL 18 on `127.0.0.1:5432`. **Later: 172.27.133.173** (§11). Both read Saleor and Odoo on **.76**. |
| Inputs | `data/processed/catalog.csv` + `attribute_schema.json` (Phase 1, re-generated here with identical SHA-256); `data/processed/id_map.csv` (**copied from .76** by the user); Saleor `women` channel through the **public** GraphQL API (no token); Odoo stock through prism-sync's **read-only DSN** |
| Outputs | Database `PRISM_Product_Search` (new, in the existing PostgreSQL): one search entry per product + colour (6,186 from the catalogue, plus products added in Odoo later), embeddings, full-text index, stock. A model test report, a `query` command to try searches, run reports in `reports/`. |
| Comes before | WP5 search API (reads the index), WP6 chat service, WP8 eval (starts from the WP4 test queries) |
| Safety | **Nothing is written to Saleor or Odoo.** Saleor is read through its public API, Odoo through a read-only database login. The only writes go to the local `PRISM_Product_Search` database. No services, timers or cron jobs are installed: jobs run by hand (decision D-15 below). |

---

## 1. Goal

Build the search index the chatbot will use, and prove it finds the right products before any API or chatbot exists. Example: after WP4,

```bash
python3 -m src.search_index.run query "black openwork cover up"
```

returns *Openwork Knit V-Neck Cover-Up with Side Slit* at the top, matched colour **Black**, ₹2,599, size One Size in stock, and the card shows "also in 2 colours".

```mermaid
flowchart LR
  CAT[("catalog.csv<br/>attribute_schema.json")] --> DOCS["Build entries<br/>1 per product + colour"]
  MAP[("id_map.csv<br/>(copied from .76)")] --> DOCS
  SAL["Saleor women channel<br/>(public API, .76)"] -->|"listed products, names,<br/>prices, images, new products"| DOCS
  DOCS --> EMB["Embed<br/>(model chosen by the test)"]
  EMB --> DB[("PRISM_Product_Search<br/>PostgreSQL 18 + pgvector<br/>on .26")]
  ODOO["Odoo stock<br/>(read-only SQL, .76)"] -->|"every 2 min<br/>(by hand / watch)"| DB
  SAL -->|"nightly shop sync<br/>(configurable)"| DB
  DB --> Q["query command<br/>(try a search)"]
  DB --> NEXT["WP5 search API"]
```

### 1.1 Facts measured on 2026-12-10

| Fact | Value | Consequence |
|---|---|---|
| Catalogue | 2,938 products, **6,186 product + colour combinations**, 20,766 SKUs | 6,186 search entries from the catalogue (D-1) |
| Text per entry, all descriptive fields incl. description | Measured 2026-12-11 with each model's tokenizer: max 563 tokens (bge), 709 (Qwen3), 731 (Gemma with real title); median 1,272 characters (description median 634, max 1,160) | The window is 1,024 tokens, so Gemma and Qwen3 cut nothing. bge-base reads only 512: 72 entries lose their last part (the tags line). |
| Tags | 3,122 distinct values, median 17 per product | Too many to be a filter: tags go into the embedding and the keyword index (D-6) |
| Price inside one product + colour | Varies by size for 57 combinations | The entry stores the lowest price ("from ₹X") and the price per size |
| Saleor public API | `products(channel: "women")` without a token returns 2,938 products with names, slugs, `externalReference`, `updatedAt`, variant SKUs, prices, `quantityAvailable`, attributes and media | No Saleor token is needed on .26 or .173 (D-10) |
| Saleor image URLs | Absolute, e.g. `http://172.27.133.76:8000/thumbnail/<media id>/512/` | Store the path only. The host comes from a setting, so a new domain later (OQ-07) needs no rebuild. |
| PostgreSQL on .26 | 18.6, `127.0.0.1:5432`; **pgvector 0.8.7 installed**, database `PRISM_Product_Search` with `vector` and `pg_trgm` created, login `prism_search` (2026-12-10) | §4.1 is done on .26 |
| Hardware on .26 | Intel i5-8400, 6 cores, AVX2, **no GPU**, 15 GB RAM (~5 GB free), 532 GB free disk | All models run on CPU. The test measures query speed on this machine. |
| Network from .26 | Saleor :8000, Odoo :8069 and Odoo PostgreSQL :5432 on .76 reachable; huggingface.co reachable | Model downloads and .76 reads work from here. Whether .76's PostgreSQL accepts the prism-sync login from .26 is checked in §10. |
| Odoo stock query | prism-sync `stock_sync.py`: `stock_quant` → `product_product` → internal `stock_location` → `stock_warehouse`, free = `quantity − reserved_quantity` per SKU | Same join, restricted to warehouse **S010** and templates under category **22** (`All / Women`), because S010 also holds other channels' stock (D-21) |

---

## 2. Decisions (2026-12-10)

All answered by the user in this session. They update the architecture doc (v2.2) and the PRD (v2).

| # | Question | Decision |
|---|---|---|
| D-1 | What is one search entry? | **One per product + colour** (6,186). Results are shown as one card per product, with the matched colour. |
| D-2 | Embedding model | **Test three local models** on this machine and keep the best: `BAAI/bge-base-en-v1.5` (baseline), `google/embeddinggemma-2`, `Qwen/Qwen3-Embedding-0.6B` (§7). No external embedding API. |
| D-3 | Keyword search | **PostgreSQL built-in full-text search** (`tsvector`, weights A/B/C) + `pg_trgm` for typos. True BM25 (ParadeDB) stays a later option. |
| D-4 | Embedded text | **Every descriptive field, including the description.** The model test also runs once without the description, to confirm it helps (§7). |
| D-5 | Tags | In the embedding **and** the keyword index. **Never a filter** (3,122 free values). |
| D-6 | Products changed or added in Odoo after the load (OQ-09) | **Follow the shop.** The index starts from `catalog.csv` and the shop sync reads the Saleor `women` channel for new, renamed and removed products (§6.3). |
| D-7 | Which price (OQ-09) | **The Saleor `women` price**, what checkout charges. The nightly report lists SKUs where Odoo's price differs (§6.3). |
| D-8 | `price_extra` sync in prism-sync (OQ-10) | **Out of WP4.** OQ-10 stays open. WP4 only reports the mismatches. |
| D-9 | Where the database runs (OQ-05) | A **new database `PRISM_Product_Search` in the existing PostgreSQL**. No new container. Develop on .26, then move to .173. |
| D-10 | How .26 reads .76 | Saleor: **public API, no token**. Odoo: **prism-sync's existing `ODOO_RO_DSN`**, copied by the user into `.env` on .26 (never printed, never committed). *Found 2026-12-10: its login `odoo_rw` has write rights, so the indexer always opens Odoo sessions read-only (§3.4).* |
| D-11 | ID list | **`id_map.csv` copied from .76** by the user. Products added in Odoo later get their Saleor ids from the shop sync. |
| D-12 | After the move to .173 | .173 still reads Saleor and Odoo on **.76** (§11). |
| D-13 | Test queries | **I draft 30–50 queries** with the correct products for each, picked from the catalogue by attribute. **The user reviews them** before the test runs. They seed WP8's golden set. |
| D-14 | Shop sync frequency | **Nightly for now, configurable.** Stock refresh every 2 minutes, also configurable. |
| D-15 | How jobs run | **By hand for now.** A foreground `watch` command runs them on the configured schedule until stopped. Scheduling (cron or systemd) is decided at the move to .173. |
| D-16 | WP4 scope | **Index + a `query` command** to try searches. The search API stays in WP5. |

### 2.1 Proposals in this draft (review)

| # | Proposal | Alternative |
|---|---|---|
| P-1 | Model choice rule: pick the best hybrid **NDCG@10** on the test queries. A slower model must beat a faster one by **≥ 0.02** to be chosen, and its **query embedding p95 must be ≤ 100 ms** on .26. | Pick the best score whatever the speed |
| P-2 | Keep the description in the embedding unless removing it **improves** hybrid NDCG@10 by ≥ 0.02 (your preference is to keep it) | Keep whichever scores higher, however small the gap |
| P-3 | Model libraries (`sentence-transformers`, CPU-only `torch`) go in a separate `requirements-index.txt`, so Phase 1/2 installs stay light | One `requirements.txt` |
| P-4 | Embeddings are cached in `search.embedding_cache` by (model, content hash). The test, rebuilds and model changes never embed the same text twice. | No cache: re-embed on each build |
| P-5 | Store image **paths**, with the host in `SALEOR_MEDIA_BASE_URL` (OQ-07) | Store the absolute URLs Saleor returns today |
| P-6 | Gate before switching to a new index version: every check in §9 passes, and hybrid Recall@50 on the test queries is within 0.02 of the model-test result. This stands in for the WP8 smoke set until it exists. | Counts only |
| P-7 | The stock refresh reads all ~20,766 women SKUs each time (well under a second), not "changed since" | A watermark like prism-sync's |
| P-8 | Odoo/Saleor price mismatches are found by read-only SQL (`list_price` + the variant's `price_extra`) during the shop sync | Skip the Odoo price check |
| P-9 | Products added in Odoo get their text from Saleor (name, description, category, type, `w-*` attributes). They have no tags, AI summary or rating, so they rank a little lower. Attribute values not in `attribute_schema.json` are reported, because filters can't reach them until the schema is re-generated. | Leave them out of the index |

---

## 3. Folder structure, running and logging

### 3.1 Folder structure

```
PRISM_Product_Recommendation/
├── .env                                  # on each host, never committed (names in .env.example)
├── requirements-index.txt                # P-3: sentence-transformers, torch (CPU), psycopg[binary], pgvector, numpy
├── data/processed/
│   ├── catalog.csv, attribute_schema.json   # Phase 1 (re-generated here)
│   └── id_map.csv                        # copied from .76 by the user (D-11)
├── evals/wp4_model_test/
│   ├── queries.json                      # D-13: rules per query, drafted, then reviewed by the user (§7.1); committed
│   ├── relevant.json                     # generated by `resolve-queries`: correct products + grade per query
│   └── queries_review.md                 # generated by `resolve-queries`: counts and sample products, for review
├── logs/search_index/
│   └── search_index_YYYYMMDD_HHMMSS.log
├── reports/
│   └── wp4_<step>_YYYYMMDD_HHMMSS.md     # one per run; committed
├── src/search_index/
│   ├── config/config.json                # §3.4
│   ├── env.py                            # .env loading (pattern of src/loader/env.py)
│   ├── checks.py                         # `checks` (§10)
│   ├── db.py                             # DDL (§4.2), writes, view swap
│   ├── id_map_load.py                    # id_map.csv → search.id_map
│   ├── entries.py                        # PURE: catalog rows (+ shop data) → one entry per product + colour (§5)
│   ├── text.py                           # PURE: embedded text, keyword parts A/B/C, content hash (§5.2)
│   ├── saleor_public.py                  # public GraphQL reads of the women channel, no token (§6.3)
│   ├── odoo_ro.py                        # read-only SQL: stock (§6.2), prices (P-8)
│   ├── embedder.py                       # model wrapper: load, prefixes, batch embed, normalise (§7)
│   ├── build.py                          # `build`: full build into a new version (§6.1)
│   ├── stock_refresh.py                  # `stock` (§6.2)
│   ├── shop_sync.py                      # `shop-sync` (§6.3)
│   ├── watch.py                          # `watch`: runs stock + shop-sync on the configured schedule (D-15)
│   ├── query.py                          # `query`: hybrid search + RRF + collapse to product (§8)
│   ├── eval_set.py                       # PURE: test-query rules → graded correct products; `resolve-queries` (§7.1)
│   ├── model_test.py                     # `model-test` (§7)
│   ├── report.py                         # reports/wp4_<step>_<timestamp>.md
│   └── run.py                            # CLI entry point
└── tests/search_index/                   # unit tests of the pure modules + fakes; no live calls
```

### 3.2 Running

```bash
pip install -r requirements.txt -r requirements-index.txt   # torch from the CPU index (§3.5)
python3 -m src.search_index.run checks                  # read-only (§10)
python3 -m src.search_index.run init-db                 # schema and tables in PRISM_Product_Search (§4.2)
python3 -m src.search_index.run load-id-map             # data/processed/id_map.csv → search.id_map
python3 -m src.search_index.run resolve-queries         # test-query rules → relevant.json + queries_review.md (no DB)
python3 -m src.search_index.run model-test [--models bge-base,embeddinggemma-2,embeddinggemma-2-title,qwen3-0.6b] [--variants with,without]
python3 -m src.search_index.run build [--model <name>] [--dry-run]     # writes a new version, not live
python3 -m src.search_index.run swap --version N        # makes version N live (asks first)
python3 -m src.search_index.run stock [--dry-run]       # Odoo free stock → index (§6.2)
python3 -m src.search_index.run shop-sync [--dry-run]   # Saleor women channel → index (§6.3)
python3 -m src.search_index.run watch                   # stock + shop-sync on the config schedule; Ctrl-C stops
python3 -m src.search_index.run query "red midi dress" [--filters '{"price_inr": {"$lte": 4000}}'] \
        [--mode hybrid|dense|lexical] [--limit 10] [--include-out-of-stock]
python3 -m src.search_index.run verify                  # read-only: every check in §9
pytest tests -q
```

- `--dry-run` reads everything and reports what would change, without writing to `PRISM_Product_Search`.
- Exit code 0 on success, 1 otherwise. Each step writes `reports/wp4_<step>_<timestamp>.md`.

### 3.3 Logging

| Where | Level | What |
|---|---|---|
| Console | INFO | Progress, counts, timings |
| `logs/search_index/search_index_<timestamp>.log` | DEBUG | Every SQL step and API page (timing, row counts). **Never** DSNs, passwords or full rows. |
| `reports/wp4_<step>_<timestamp>.md` | — | Step, mode, model, index version, input SHA-256s (`catalog.csv`, schema, `id_map.csv`), counts, re-embedded count, drift lists, check results |

### 3.4 `src/search_index/config/config.json`

```json
{
  "catalog": "data/processed/catalog.csv",
  "attribute_schema": "data/processed/attribute_schema.json",
  "id_map": "data/processed/id_map.csv",
  "expected": {"products": 2938, "colourways": 6186, "skus": 20766,
               "catalog_sha256": "903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824",
               "schema_sha256": "ee74d6950ff15f73e2bdf425761df86fa27d77ec94c3ce4aa3f41cb7cf180d57"},

  "saleor": {"channel": "women", "page_size": 50, "thumbnail_size": 512},
  "odoo": {"women_categ_id": 22, "warehouse_code": "S010"},

  "entry_text": {
    "template_version": 1,
    "embed_fields": ["title", "product_type", "category", "color", "ai_summary", "description",
                     "material", "fit", "style", "pattern", "length", "silhouette", "season",
                     "closure", "best_for", "care", "tags"],
    "lexical": {"A": ["title", "product_type"],
                "B": ["color", "material", "fit", "style", "pattern", "length", "silhouette",
                      "season", "closure", "tags"],
                "C": ["ai_summary", "description", "best_for", "care"]},
    "filter_columns": ["product_type", "category", "color", "material", "fit", "style", "pattern",
                       "length", "silhouette", "season", "closure"]
  },

  "models": {
    "bge-base":         {"hf_id": "BAAI/bge-base-en-v1.5", "dim": 768, "max_tokens": 512,
                         "query_prefix": "Represent this sentence for searching relevant passages: ",
                         "doc_prefix": ""},
    "embeddinggemma-2": {"hf_id": "google/embeddinggemma-2", "dim": 768, "max_tokens": 8192,
                         "query_prefix": "task: search result | query: ",
                         "doc_prefix": "title: none | text: ",
                         "dtype": "float32"},
    "embeddinggemma-2-title": {"hf_id": "google/embeddinggemma-2", "dim": 768, "max_tokens": 8192,
                         "query_prefix": "task: search result | query: ",
                         "doc_prefix": "title: {title} | text: ", "dtype": "float32"},
    "qwen3-0.6b":       {"hf_id": "Qwen/Qwen3-Embedding-0.6B", "dim": 1024, "max_tokens": 8192,
                         "query_prefix": "Instruct: Given a shopper's request, retrieve matching women's fashion products\nQuery:",
                         "doc_prefix": ""}
  },
  "model": "",

  "retrieval": {"rrf_k": 60, "per_list": 100, "exact_scan_below": 2000, "max_colourways_per_product": 2},

  "schedule": {"stock_every_minutes": 2, "shop_sync": "nightly", "shop_sync_at": "02:00"}
}
```

- `model` starts **empty**. `build` refuses to run until the model test has picked one and it is written here (or passed with `--model`).
- Prefixes are copied from each model's published `config_sentence_transformers.json` (read 2026-12-10), not guessed. EmbeddingGemma 2: `query` = `task: search result | query: `, `document` = `title: none | text: `; run in float32 or bfloat16, never float16. Qwen3's published default query instruction is a generic web-search one; the shopper-specific instruction above follows Qwen's advice to write one per task. bge-base publishes no prompts; its documented retrieval instruction is used. `embeddinggemma-2-title` is the same model with the product title in the document prefix (`title: {title} | text: …`), which Google's card also allows (decision 2026-12-10: test both).
- `schedule.shop_sync` takes `"nightly"` (at `shop_sync_at`) or a number of minutes (D-14).

**Secrets and hosts** go in `.env` (names in `.env.example`): `PRISM_SEARCH_DSN` (the `prism_search` login to the local `PRISM_Product_Search` database), `ODOO_RO_DSN` (prism-sync's read-only login to .76's Odoo database, copied by the user), `SALEOR_GRAPHQL_URL` (`http://172.27.133.76:8000/graphql/`, public, **no token**), `SALEOR_MEDIA_BASE_URL` (`http://172.27.133.76:8000` today), and optionally `HF_HOME` (model cache). The indexer uses no Saleor token. **Every Odoo connection is opened with `options='-c default_transaction_read_only=on'`**, so PostgreSQL rejects any write even though the login `odoo_rw` has INSERT/UPDATE rights (checked 2026-12-10). A unit test proves the option is always set.

### 3.5 Model runtime

- `sentence-transformers` on CPU for all three models. `torch` comes from the CPU wheel index (`--index-url https://download.pytorch.org/whl/cpu`), so no CUDA libraries are downloaded.
- Embeddings are L2-normalised and compared by cosine distance (`vector_cosine_ops`).
- The models download once into the Hugging Face cache (about 0.4 GB for bge-base and 1–3 GB each for the other two). All three are ungated on Hugging Face: Apache 2.0 for EmbeddingGemma 2 and Qwen3, MIT for bge-base.
- ONNX export is a later speed-up. It is not needed to choose a model.

---

## 4. Database

### 4.1 One-off set-up by the user on .26 (needs sudo / the PostgreSQL superuser)

```bash
sudo apt install postgresql-18-pgvector
sudo -u postgres psql -c "CREATE ROLE prism_search LOGIN PASSWORD '<choose one>'"
sudo -u postgres createdb -O prism_search PRISM_Product_Search
sudo -u postgres psql -d PRISM_Product_Search -c "CREATE EXTENSION vector; CREATE EXTENSION pg_trgm;"
```

**The name has capital letters.** Command-line tools (`createdb`, `psql -d`) and DSNs (`dbname=PRISM_Product_Search`) take it as written. Inside SQL it must be double-quoted (`CREATE DATABASE "PRISM_Product_Search"`, `\c "PRISM_Product_Search"`); unquoted, PostgreSQL folds it to lower case and finds no such database.

Then put `PRISM_SEARCH_DSN=host=127.0.0.1 port=5432 dbname=PRISM_Product_Search user=prism_search password=…` in `.env`. The indexer uses this login only, and it owns nothing outside `PRISM_Product_Search`. The extensions are created by the superuser because pgvector may not be a trusted extension.

### 4.2 Schema (`init-db`, schema `search`)

```sql
CREATE SCHEMA IF NOT EXISTS search;

CREATE TABLE search.id_map (            -- from id_map.csv (D-11); shop-only products are added by shop-sync
  sku text PRIMARY KEY, product_id text NOT NULL, colourway_key text NOT NULL,
  saleor_product_id text, saleor_variant_id text, saleor_slug text,
  odoo_template_id bigint, odoo_product_id bigint,
  source text NOT NULL DEFAULT 'catalog',   -- 'catalog' | 'shop'
  loaded_at timestamptz, source_commit text);

-- One table per index version; the live one is reached through a view (§6.1)
CREATE TABLE search.colourway_doc_v1 (
  doc_id            text PRIMARY KEY,       -- colourway_key = product_id || '--' || lower(colour)
  product_id        text NOT NULL,          -- dataset product_id, or the Saleor externalReference (odoo-tmpl-<id>)
  source            text NOT NULL,          -- 'catalog' | 'shop'
  saleor_product_id text NOT NULL, saleor_slug text NOT NULL,
  name              text NOT NULL,          -- the Saleor name (follows renames, D-6)
  colour_name       text NOT NULL,          -- as written
  attrs             jsonb NOT NULL,         -- filter columns, lower-cased as in attribute_schema.json
  price_inr         numeric(10,2) NOT NULL, -- lowest Saleor women price of the colourway (D-7)
  price_max_inr     numeric(10,2) NOT NULL,
  variant_prices    jsonb NOT NULL,         -- {"m": 4399, "2xl": 4899}
  rating numeric(3,2), review_count int,
  sizes text[] NOT NULL, sizes_in_stock text[] NOT NULL, in_stock boolean NOT NULL,
  variant_ids       jsonb NOT NULL,         -- {"m": "UHJvZHVjdFZhcmlhbnQ6…"}
  image_path        text,                   -- '/thumbnail/<media id>/512/' (P-5)
  colour_count      int NOT NULL,           -- colours of the product, for "also in N colours"
  codes             text[] NOT NULL,        -- SKUs
  embed_text text NOT NULL, lex_tsv tsvector NOT NULL,
  embedding vector(768) NOT NULL,           -- dimension of the chosen model (1024 for qwen3-0.6b)
  image_embedding vector(768),              -- reserved for image search, null in WP4
  content_hash text NOT NULL, embed_model text NOT NULL, schema_hash text NOT NULL,
  created_at timestamptz, saleor_updated_at timestamptz,
  updated_at timestamptz NOT NULL DEFAULT now());
-- indexes per version: hnsw (embedding vector_cosine_ops); gin (lex_tsv); gin (name gin_trgm_ops);
-- gin (codes); gin (attrs jsonb_path_ops); gin (sizes_in_stock); btree (price_inr); btree (product_id)

CREATE VIEW search.colourway_doc_live AS SELECT * FROM search.colourway_doc_v1;

CREATE TABLE search.variant_stock (sku text PRIMARY KEY, doc_id text NOT NULL, size text NOT NULL,
  quantity_free numeric NOT NULL, as_of timestamptz NOT NULL);

CREATE TABLE search.embedding_cache (model text, content_hash text, embedding real[] NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (model, content_hash));   -- P-4

CREATE TABLE search.index_version (version int PRIMARY KEY, model text NOT NULL, dim int NOT NULL,
  template_version int NOT NULL, schema_hash text NOT NULL, catalog_sha256 text NOT NULL,
  id_map_sha256 text NOT NULL, docs int, re_embedded int, started_at timestamptz,
  finished_at timestamptz, status text, live boolean NOT NULL DEFAULT false);
```

`init-db` creates the schema and the model-independent tables (`id_map`, `variant_stock`, `embedding_cache`, `index_version`). A version table and the view are created by `build` and `swap`, because the `embedding` dimension is only known once the model is chosen.

Every version table has the same columns. Only the `embedding` dimension depends on the model, which is why a model change is a new version, not an `ALTER`.

---

## 5. Search entries

### 5.1 One entry per product + colour (D-1)

| Field | From |
|---|---|
| `doc_id`, `product_id`, `colour_name`, `codes`, `sizes` | `catalog.csv` rows of that product and lower-cased colour (6,186). Sizes lower-cased. |
| `name`, `saleor_slug`, `saleor_product_id`, `variant_ids` | Saleor (by SKU through `search.id_map`). The name follows renames made in Odoo (D-6). |
| `price_inr`, `price_max_inr`, `variant_prices` | Saleor `women` price per SKU (D-7). Not part of the embedded text or the hash. |
| `attrs` | The filter columns from `catalog.csv`, lower-cased exactly as in `attribute_schema.json` (so a filter value from the schema always matches) |
| `rating`, `review_count`, `created_at` | `catalog.csv` |
| `image_path` | The first Saleor image assigned to a variant of this colour (2,719 colour-matched images exist). Otherwise the product thumbnail. |
| `sizes_in_stock`, `in_stock` | `search.variant_stock` (§6.2): sizes with free stock > 0 |
| `colour_count` | Number of colours of the product |

### 5.2 Embedded text and keyword text (D-4, D-5)

Embedded text, one line per field in `entry_text.embed_fields`, empty fields left out. Example (shortened):

```
Openwork Knit V-Neck Cover-Up with Side Slit
Type: Swimwear. Category: One-Piece Swimsuits. Colour: Black.
Summary: A long sleeve openwork knit cover-up with a deep V-neck and side slit, made from 100% polyester…
Description: …
Material: Polyester, Mesh, Knit. Length: Long. Fit: … Style: … Pattern: … Silhouette: … Season: … Closure: …
Best for: Beach, vacation, poolside. Care: …
Tags: beach; beach cover-up; beach vacation; boho; casual; cover-up; long sleeve; mesh; v-neck; …
```

- The document prefix of the model (config) goes in front. The query prefix is used only for shopper queries.
- Keyword text: weight **A** = title, product type; **B** = colour, attribute values, tags; **C** = AI summary, description, best_for, care. Built as `setweight(to_tsvector('english', …), 'A') || …`.
- `content_hash` = SHA-256 of (template version, model, embedded text). An entry is re-embedded only when this changes. Price and stock changes never re-embed.
- For products added in Odoo (P-9), the same template is filled from Saleor: name, description (EditorJS → plain text), category, product type, `w-*` values, colour. Summary, tags, rating, best_for and care stay empty.

---

## 6. Build and updates

### 6.1 Full build (`build`) and switching versions (`swap`)

1. Check inputs: `catalog.csv` and schema SHA-256 = `expected`; `search.id_map` loaded with 20,766 catalogue rows.
2. Read the Saleor `women` channel in full (public API, ~60 pages of 50 products).
3. Read Odoo free stock (§6.2).
4. Build the entries (§5), compute hashes, take embeddings from the cache, embed only the missing ones (batches, CPU).
5. Write `search.colourway_doc_v<N+1>` and its indexes, and record it in `search.index_version`.
6. Run every check in §9 against the new version, and the P-6 gate.
7. `swap --version N+1`: re-runs the stock refresh for the new table, then replaces the view `search.colourway_doc_live` in one transaction. The previous version is kept, so `swap --version N` is the rollback. `swap` shows the version summary and asks before it switches.

A build is needed when the model, the embedded-text template, the attribute schema or the catalogue snapshot changes. A second build with the same inputs re-embeds **0** entries.

### 6.2 Stock refresh (`stock`; every 2 min under `watch`)

Read-only SQL through `ODOO_RO_DSN` (P-7):

```sql
SELECT p.default_code AS sku,
       COALESCE(SUM(q.quantity - q.reserved_quantity), 0) AS quantity_free
FROM product_product p
JOIN product_template t ON t.id = p.product_tmpl_id
JOIN product_category c ON c.id = t.categ_id
LEFT JOIN stock_quant q ON q.product_id = p.id AND q.location_id IN (
     SELECT l.id FROM stock_location l JOIN stock_warehouse w ON w.id = l.warehouse_id
     WHERE l.usage = 'internal' AND w.code = %(warehouse)s)          -- 'S010'
WHERE c.parent_path LIKE %(women_path)s                              -- parent_path of category 22 || '%'
  AND p.active AND COALESCE(p.default_code, '') <> ''
GROUP BY p.default_code;
```

- The rows go into `search.variant_stock`, updating only the SKUs whose quantity changed. Then `sizes_in_stock` and `in_stock` are recomputed for the affected entries of the live version, in place, with no re-embedding.
- SKUs in Odoo but not in the index (a product too new for the last shop sync) are counted in the report.
- Target: **< 10 s** for the whole refresh.

### 6.3 Shop sync (`shop-sync`; nightly under `watch`, configurable)

Reads the whole Saleor `women` channel through the public API, compares it with the live index, and applies:

| Case | Action |
|---|---|
| Known SKU, name/slug/image changed (an Odoo rename via D-20) | Update the entry. The name is in the embedded text, so the entry is re-embedded. |
| Known SKU, price changed | Update the price fields only (no re-embedding) |
| New product (`externalReference` `odoo-tmpl-<id>`, not in `catalog.csv`) | Add its SKUs to `search.id_map` (`source = 'shop'`) and build its entries from Saleor data (P-9) |
| A colour gained or lost sizes | Recompute `sizes`, `codes`, `variant_ids` |
| Every SKU of an entry gone from the `women` listing (archived in Odoo) | Delete the entry |

The report also lists, **without changing anything**:
- Saleor products missing from `search.id_map`, and `search.id_map` rows missing from Saleor.
- **Odoo vs Saleor price mismatches** per SKU (P-8: `list_price` + `price_extra` of the variant's attribute values, read-only SQL). This is the visible symptom of OQ-10.
- Attribute values of new products that are not in `attribute_schema.json` (P-9).

### 6.4 `watch` (D-15)

A foreground loop for development: `stock` every `schedule.stock_every_minutes`, `shop-sync` per `schedule.shop_sync`. It logs each run, survives a failed run (logs it and waits for the next one), and stops on Ctrl-C. Nothing is installed. Cron or systemd is decided at the move to .173.

---

## 7. Model test (`model-test`, D-2, D-4, D-13)

### 7.1 Test queries (`evals/wp4_model_test/queries.json`)

Drafted by the implementing session, **reviewed by the user before the test runs** (⏸). About 40 queries:

| Slice | Count | Example | Correct products |
|---|---|---|---|
| Product name (some with typos) | 6 | "openwork knit cover up", "moissanit ring" | The named product |
| Type + attributes | 10 | "black velvet midi dress", "high waisted wide leg pants" | Products matching those attribute values |
| Colour and size wording | 6 | "red dress" (scarlet, burgundy count), "XXL top" (2XL counts) | By attribute values incl. every matching spelling |
| Intent / occasion | 10 | "something flowy for a beach trip", "office wear that isn't boring" | By attributes + best_for + tags. The reviewer checks these closely. |
| Indian vocabulary | 4 | "one piece for a party", "western top for college" | By type + occasion |
| No match | 4 | "men's shirt", "saree" | None (shown in the report, not scored) |

Each query in `queries.json` has a rule for **exact** matches (grade 2) and one for **close** matches (grade 1), for example `{"category": ["dresses"], "length": ["midi"], "color_family": ["red"]}` (exact) and burgundy/wine midi dresses (close). Colour families (which of the 716 colour spellings count as "red", "navy"…) are listed once at the top of the file. `resolve-queries` turns the rules into `relevant.json` (product → grade) and `queries_review.md` (counts and sample products). The reviewer edits the rules, never the generated files. Relevance is per product (the card level), after collapsing colours.

Decided 2026-12-10:
- **Two grade levels**: 2 = exactly what was asked, 1 = close. NDCG uses the grades; Recall counts both.
- **Constraints are separate filters**: "black dress under 3000" is stored as text `black dress` + filter `price_inr ≤ 3000`, applied as a hard filter to every model, as WP6 will do. Size filters list every spelling (`2xl`, `xxl`).
- **Broad queries stay**: Recall@50 is divided by min(50, number of correct products), so a perfect top 50 scores 1.0 even for "black dress".
- **Broad intent rules are tightened**: an exact match needs two signals (e.g. date night **and** evening style **and** mini/bodycon/satin), aiming at ~50 or fewer exact products, so NDCG@10 can tell the models apart. The broader rule becomes the close rule.
- Draft (2026-12-10): 40 queries (6 name, 10 type + attributes, 6 colour/size, 10 intent, 4 Indian vocabulary, 4 no match); 1–82 exact products per query.

### 7.2 Runs and metrics

- Models: `bge-base`, `embeddinggemma-2` (`title: none`), `embeddinggemma-2-title` (real title in the prefix), `qwen3-0.6b`. Variants: **with** and **without** the description. **8 runs** (decided 2026-12-10).
- Modes per run: dense only, and hybrid (dense + the same full-text query, RRF k = 60, collapse to product). Keyword-only is run once as a reference.
- Dense ranks are computed exactly in memory from the embedding cache. The full-text list comes from PostgreSQL: `model-test` (re)creates a scratch table `search.model_test_doc` (doc_id, product_id, name, weighted `lex_tsv`) in `PRISM_Product_Search`. Same RRF as §8. The `pg_trgm` name list is added when the full-text list has fewer than 10 entries. Each list keeps at most 2 colours per product before fusion.
- Metrics: **Recall@50** (capped, see §7.1), **NDCG@10** (graded), **MRR@10** (first grade-2 hit) per slice and overall; **query embedding p50/p95** (one query at a time, warm, on .26); build time and peak RAM per model.
- Report `reports/wp4_model_test_<timestamp>.md` with the table and a recommendation by the P-1/P-2 rules. ⏸ The user picks the model. The choice goes into `config.json` `model`.
- How it runs on a 16 GB machine (added 2026-12-11, after the first attempt froze the PC): one model per child process (the parent only merges `reports/model_test_parts/<model>.json`); 3 threads, batches of 8, lowest CPU and disk priority; a free-memory guard before each chunk (`runtime` in `config.json`); started inside a capped systemd scope (`systemd-run --user --scope -p MemoryHigh=5G -p MemoryMax=6G -p MemorySwapMax=2G`). All models run in float32. Re-embedding 48 cached entries with these settings gave cosine 1.000000 to the cached vectors, so the limits change speed only.

### 7.3 Result (2026-12-11, `reports/wp4_model-test_20261211_105007.md`)

| Model (with description) | Hybrid NDCG@10 | Hybrid Recall@50 | Dense NDCG@10 | Query p95 | Peak RAM | Embedding speed on .26 |
|---|---|---|---|---|---|---|
| **embeddinggemma-2** | **0.687** | **0.810** | 0.692 | 74 ms | 4.7 GB | ~0.9 entries/s (full build ~2 h) |
| embeddinggemma-2-title | 0.685 | 0.802 | 0.683 | 75 ms | 4.7 GB | same |
| qwen3-0.6b | 0.644 | 0.748 | 0.601 | 215 ms | 3.8 GB | ~1.0 entries/s |
| bge-base | 0.631 | 0.731 | 0.585 | 39 ms | 1.3 GB | ~3.5 entries/s |
| keyword only | 0.550 | 0.496 | — | 2 ms (SQL) | — | — |

- **Chosen: `embeddinggemma-2`, with the description** (user, 2026-12-11). It beats bge-base by 0.056 (P-1); Qwen3 is out on speed (p95 > 100 ms); the real-title prefix scored the same, so the default `title: none` is kept; without the description it scored 0.687 too, so the description stays (P-2).
- Gemma wins every slice; the gap is largest on shopper phrasing (intent 0.48 vs 0.40, Indian vocabulary 0.46 vs 0.35 for bge-base).
- With Gemma, hybrid (0.687) and dense only (0.692) tie. **Hybrid stays as designed** (user, 2026-12-11): keyword search protects SKU, model-number and rare-name lookups that the 36 scored queries barely cover. Weighting is tuned in WP8.
- Weak queries for every model: `i10` "something warm to layer over a dress" (≤ 0.04) and `i02` "office wear that isn't boring" (≤ 0.37). They go to the WP8 golden-set review (the rule or the catalogue labels may be the cause).
- Cost to keep in mind for WP5/.173: the search service holds ~4.7 GB of RAM for the model, and a full re-embed takes ~2 h on .26's CPU. Entries are cached by text hash, so only changed entries are re-embedded.

---

## 8. The `query` command (D-16)

A development tool, not the WP5 API. It shows what the index can do:

1. A 15-digit input is a SKU: exact lookup on `codes`, one card.
2. Otherwise: embed the query (query prefix), build `websearch_to_tsquery('english', …)`, and run one SQL statement. That statement filters (from `--filters`, validated against `attribute_schema.json`; unknown values are dropped with a warning), takes the dense top 100 and the full-text top 100 inside the filter, fuses them with RRF (k = 60), and adds a `pg_trgm` name list when the full-text list is short. This is architecture §8.2.
3. Out-of-stock entries are hidden unless `--include-out-of-stock`. With filters that leave fewer than 2,000 rows, it forces an exact vector scan. Otherwise HNSW with `hnsw.iterative_scan = relaxed_order`.
4. Collapse to one card per product (best colour wins, at most 2 colours before collapsing).
5. Print: rank, product name, matched colour, from-price, sizes in stock, "also in N colours", dense rank, keyword rank, RRF score, SQL time.

`--mode dense|lexical` runs one list only, for comparison.

---

## 9. Checks (`verify`, and at the end of `build` for the new version)

| Check | Rule |
|---|---|
| Inputs | `catalog.csv` and schema SHA-256 = `expected`; `id_map.csv` 20,766 rows, SKU unique; its SHA-256 recorded |
| Entries | Catalogue entries = 6,186; every catalogue SKU in exactly one entry; shop-only entries counted and listed. **Men's products** (title or type says men's: 29 men's pants on 2026-12-10) are indexed like any product (they are in the shop's women channel) and listed in every build report, so the data can be fixed in Odoo later (decided 2026-12-10). |
| Completeness | Every entry has an embedding of the model's dimension, a non-empty `lex_tsv`, Saleor ids and slug, a price, and an image path (missing images listed) |
| Filter values | Every `attrs` value and size of a catalogue entry is in `attribute_schema.json` |
| Prices | `price_inr` = lowest Saleor `women` price of the entry's SKUs, for all entries |
| Stock | `search.variant_stock` covers every indexed SKU; `sizes_in_stock` / `in_stock` agree with it; a stock refresh takes < 10 s |
| Re-run | A second `build` with the same inputs re-embeds 0 entries |
| Spot check | `openwork-v-neck-slit-cover-up`: 3 entries (beige, black, white), sizes `one size`, ₹2,599 |
| Query smoke | `query "black openwork knit v-neck cover-up with side slit"` (its full name) → that product first, colour Black (decided 2026-12-11: the generic "black openwork cover up" matches 25 openwork cover-ups, so it is not a pass/fail test); `query <one of its SKUs>` → that product; P-6 gate on the test queries |

---

## 10. Server checks (`checks`, read-only, first)

Written to `reports/wp4_checks_<timestamp>.md`. *Run 2026-12-10: all pass; one warning (`odoo_rw` write rights).*

| # | Check |
|---|---|
| 1 | CPU, RAM, free disk on .26; free space in the Hugging Face cache |
| 2 | PostgreSQL 18 reachable with `PRISM_SEARCH_DSN`; extensions `vector` (≥ 0.8, for iterative HNSW scans) and `pg_trgm` present in `PRISM_Product_Search`. *Done 2026-12-10: vector 0.8.7, pg_trgm 1.6, login `prism_search` can create objects.* |
| 3 | `ODOO_RO_DSN` connects **from .26** (if .76's PostgreSQL refuses the host, stop and ask: allowing .26 is a change on .76); the session reports `transaction_read_only = on`; the login is not a superuser (write rights are reported as a warning while it is `odoo_rw`); category 22 has 2,938 templates and 20,766 active SKUs; warehouse S010 exists. *Checked by hand 2026-12-10: all pass, `odoo_rw` has write rights.* |
| 4 | Saleor public API: `products(channel: "women")` total = 2,938 without a token |
| 5 | `catalog.csv` and `attribute_schema.json` SHA-256 = `expected`; `id_map.csv` present with 20,766 rows |
| 6 | huggingface.co reachable; the three model ids resolve |

---

## 11. Moving to .173 (later)

.173 keeps reading Saleor and Odoo on .76 (D-12). Checklist, to be completed when the move is planned:

1. The existing PostgreSQL on .173: version, matching pgvector package, then the §4.1 set-up.
2. Clone the repo, `.venv`, both requirements files. Copy `.env` (new `PRISM_SEARCH_DSN`, the same `ODOO_RO_DSN`, Saleor URLs) and `id_map.csv`. Phase 1 re-generated with the same SHA-256.
3. .76's PostgreSQL must accept the read-only login from .173 (check 3).
4. Either `pg_dump`/`pg_restore` `PRISM_Product_Search` from .26 (same model, no re-embedding) or `build` + `swap` on .173. Then `stock`, `shop-sync`, `verify`.
5. Decide scheduling (cron or systemd) for `stock` and `shop-sync` (D-15).

---

## 12. Out of scope

- The search API (WP5), query understanding (WP6), the chat widget (WP7) and the full eval (WP8). WP4's test queries are WP8's seed.
- The reranker, ParadeDB BM25 and image embeddings (the column is reserved).
- Syncing `price_extra` edits to Saleor (OQ-10). WP4 reports the mismatches only.
- Storefront page caching (R-15): a chat card can show a newer price than a cached product page for up to an hour.
- Any write to Saleor or Odoo, and installing services, timers or cron jobs.

---

## Appendix A. Steps for the user (outside the indexer)

| When | Where | Step |
|---|---|---|
| Before `checks` | .26 | §4.1: install pgvector, create the `prism_search` login and the `PRISM_Product_Search` database, create the extensions. **Done 2026-12-10** (password in `.env`). |
| Before `checks` | .76 → .26 | Copy `data/processed/id_map.csv` from the .76 checkout to `data/processed/id_map.csv` here. **Done 2026-12-10** (20,766 rows). |
| Before `checks` | .76 → .26 | Copy prism-sync's `ODOO_RO_DSN` value from its `.env` on .76 into this repo's `.env` (not printed, not committed). **Done 2026-12-10** (login `odoo_rw`, write rights: see D-10). |
| If check 3 fails | .76 | Decide whether .76's PostgreSQL may accept that login from .26 (`pg_hba.conf` + reload is a live-system change) |
| After `model-test` | — | Review the report and pick the model (done 2026-12-11: `embeddinggemma-2`) |

## Appendix B. Handoff prompt (paste into Claude Code on .26)

> You are working on **172.27.133.26** in `/home/arsha/Desktop/PRISM_Product_Recommendation`. Implement and run **WP4: Search index** as specified in `docs/wp4_index.md`. Read it fully, then `prd_architecture.md` §7–§8 and `docs/prd_requirements.md`.
>
> **Setup**
> 1. Branch `feature/wp4-index` from the branch with `docs/wp4_index.md`. Use the project `.venv`. Add `requirements-index.txt` (P-3; torch from the CPU index). Run `pytest -q` first: the existing 78 tests must still pass.
> 2. Check that I've done Appendix A (pgvector + database, `id_map.csv`, `ODOO_RO_DSN` in `.env`). Ask me for anything missing. Never print or commit secrets. There is no Saleor token: Saleor is read through its public API only.
>
> **Build** `src/search_index/` and `tests/search_index/` as in §3–§9. Keep `entries.py` and `text.py` pure and unit-tested. Use fakes for Saleor, Odoo and the database in tests.
>
> **Run, stopping for my confirmation at every ⏸:**
> 1. `checks` → `reports/wp4_checks.md`. ⏸ Show me any failure (especially check 3).
> 2. `init-db`, `load-id-map`.
> 3. Draft `evals/wp4_model_test/queries.json` (§7.1). ⏸ I review the queries and their correct products.
> 4. `model-test` (all 3 models × with/without description). ⏸ I pick the model from the report.
> 5. `build` with the chosen model, `verify`. ⏸ Then `swap`.
> 6. `stock` twice (the second must change nothing), `shop-sync --dry-run`, then `shop-sync`. `query` the spot checks in §9.
>
> **Rules**
> - Never write to Saleor or Odoo. Odoo is read only through `ODOO_RO_DSN`, Saleor only through the public API.
> - Do not install services, timers or cron jobs, and do not change anything on .76. Ask me.
> - Never switch branches in any prism-sync checkout.
> - If something in the spec is unclear or wrong for this machine (a model card prefix, a pgvector limit, an Odoo column), stop and ask with concrete options. P-1…P-9 are proposals: use them unless I say otherwise.
> - Commit only when I ask; never push.
> - At the end, report: entry counts, re-embedded counts, model test table, build and refresh times, query examples, drift lists, and anything that failed.
