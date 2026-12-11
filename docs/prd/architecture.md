# Hybrid Semantic Product Search Chatbot — Architecture

> **About this file.** `docs/prd/architecture.md` is the **architecture and design document** (its own version 2.3), formerly `hybrid_search_architecture.md`. The **requirements** are in `docs/prd/requirements.md` (PRD v2.0). It replaces the original PRD v1.0, the PDF `docs/prd/archive/prd_v1.pdf`. Mentions of "PRD v1" below mean that PDF, not this file.

| Item | Value |
|---|---|
| Version | 2.1. **Changed 2026-12-08 (2.0):** the source is now the open Livostyle dataset instead of the client's Magento CSV; preprocessing and AI enrichment are removed. **2.1 (2026-12-08, evening):** updated to the as-built state after WP1, WP3, the women storefront, women order routing and the prism-sync women product sync (D-20, D-21). **2.2 (2026-12-10):** WP4 decisions (D-22 to D-26): index on .26 then .173 in an existing PostgreSQL, embedding model chosen by test, all descriptive fields embedded, the index follows the shop, Saleor price; answers OQ-05 and OQ-09. **2.3 (2026-12-11):** WP4 built and verified on .26: EmbeddingGemma 2 chosen by the model test (§7.3), index version 2 live, all checks pass; the index follows the shop for entry counts and products added in Odoo (§7.4); stock every 30 min; hybrid SQL as built (§8.2), 34 ms p95. Spec and results: `docs/specs/search_index.md`. PRD v2: `docs/prd/requirements.md`. |
| Date | 2026-12-11 (v2.2: 2026-12-10; v2.0/2.1: 2026-12-08; v1.0: 2026-12-04) |
| Status | **WP0 (for WP3), WP1 and WP3 done and verified** on the .76 server (172.27.133.76): 2,938 products / 20,766 variants / 14,102 images live in Saleor's `women` channel and in Odoo under `All / Women`, stock seeded (§6.0). Women storefront live at `http://172.27.133.76:8302/` (widget not yet built). **WP4 index built and verified on .26 (2026-12-11):** `PRISM_Product_Search` version 2 live (6,186 entries, EmbeddingGemma 2, hybrid search; `docs/specs/search_index.md` §9.1). Next in the plan (§14): WP5 search API. Specs: `docs/specs/ingestion.md`, `docs/specs/shop_load.md`, `docs/specs/search_index.md`. |
| Scope | Open women's fashion dataset (JSON) → flat catalogue + attribute schema → Odoo and Saleor (new women's channel) → hybrid search index → product-search chatbot in the storefront |
| Inputs | [Livostyle Women's Fashion Catalog — Open Data](https://github.com/arturayupov/womens-fashion-catalog-open-data) (MIT, pinned to commit `0ce98ce`, synced 2026-10-18), `docs/prd/requirements.md` (PRD v2, 2026-12-10; v1 `docs/prd/archive/prd_v1.pdf` kept as history), `docs/reference/prism_sync.md`, the old POC in `poc1_virtual_shopping_bot` (schema generator and filter-extraction prompt) |
| Code read | `prism-sync` (branch `develop`; `main` commit `c238cdc` for D-20), `retail_shared_mcp` (`main`), `prism_voice_backend` (`main`), `saleor-platform`, `saleor-storefront` (local copies), and live Saleor GraphQL (read-only) |

## How to read this document

| You are… | Read |
|---|---|
| A decision-maker | §1 Summary, §12 Risks and open questions, §13 Rollout |
| A tech lead | §2 Landscape, §3 Architecture, §11 Fit with PRISM, §14 Work packages |
| An engineer | §4 to §10 and the appendices |
| The coding agent on the server | §14 (your work package), then the sections it references and Appendix F |

## Terminology

| Term | Meaning |
|---|---|
| **Style** | One product in the dataset (one Shopify product), for example "Openwork Knit V-Neck Cover-Up with Side Slit". One Odoo product template and one Saleor product. Its key is the dataset `product_id`. |
| **Colourway** | A style in one colour, for example the cover-up in White. The search document unit. |
| **Variant** | A colourway in one size. One SKU, one Odoo `product.product`, one Saleor `ProductVariant`. |
| **Catalogue file** | `data/processed/catalog.csv`: the dataset flattened to one row per SKU, with INR prices (WP1, `docs/specs/ingestion.md`). |
| **Attribute schema** | `data/processed/attribute_schema.json`: every filterable column with its type (enum, number range, date, free text) and, for enums, the lower-cased value list. Generated from the catalogue file with the old POC's schema-generator logic. |
| **Search index** | The `search` schema in `PRISM_Product_Search`: colourway documents with filter attributes, a vector embedding and a full-text index. |
| **Search API** | The new FastAPI service that runs hybrid retrieval. |
| **Chat service** | The new FastAPI service that runs the chatbot conversation (LLM + tools). |
| **Loader** | The new offline job that writes the catalogue file into Odoo and Saleor. |
| **Women channel** | The new Saleor channel (slug `women`, INR) for the new storefront. |
| **D / R / OQ / WP** | Decision / risk / open question / work package. |

---

## 1. Summary

### 1.1 What we are building

A chatbot in a new women's fashion storefront on Saleor. A shopper types a request like *"a flowy maxi dress for a beach vacation under ₹5,000 in size M"*. The bot turns it into a semantic query plus hard filters, runs hybrid retrieval (keyword + vector, fused with RRF), and answers with real products only. Prices and stock come from data, never from the LLM.

The catalogue comes from an open, MIT-licensed women's fashion dataset (Livostyle, 2,938 products, 20,766 SKUs, with descriptions, attributes and images). It is already clean and attribute-rich, so there is **no preprocessing and no AI enrichment**. It is flattened to one row per SKU with INR prices, loaded into Odoo and Saleor, and indexed in PostgreSQL with pgvector. The filters the chatbot can use come from an attribute schema generated from the data.

**The big picture**

```mermaid
flowchart TB
  subgraph PREP["① Get the catalogue ready (once at launch)"]
    direction LR
    DS[("Open fashion dataset<br/>2,938 products<br/>with photos")] --> FLAT["Flatten it<br/>one row per size,<br/>₹ prices"]
    FLAT --> SCHEMA["List the filters<br/>colours, sizes,<br/>types, lengths…"]
  end

  PREP -->|catalogue| ODOO["Odoo<br/>back office:<br/>products and stock"]
  PREP -->|catalogue + photos| SALEOR["Saleor<br/>online shop:<br/>pages, cart, checkout"]
  PREP -->|catalogue + filters| INDEX[("Search index<br/>finds by meaning<br/>and by keyword")]
  ODOO -->|stock updates| SALEOR
  ODOO -->|stock updates| INDEX

  subgraph CHAT["② Shopper chats (every message)"]
    direction LR
    SHOP["Shopper types<br/>'black party dress<br/>under ₹3,000'"] --> BOT["Chatbot"]
    BOT --> AI["AI model<br/>understands the ask,<br/>writes a short reply"]
    BOT --> CARDS["Product cards<br/>real price and stock"]
  end

  INDEX -->|matching products| CHAT
  CHAT -->|opens a product, buys| SALEOR

  classDef new fill:#dbeafe,stroke:#2563eb,color:#111
  classDef existing fill:#f3f4f6,stroke:#6b7280,color:#111
  class FLAT,SCHEMA,INDEX,BOT,CARDS new
  class DS,ODOO,SALEOR,AI existing
```

*Blue = new things we build. Grey = what already exists. Detailed diagrams for engineers: §3.1 and §3.3.*

1. **Flatten.** We take the open dataset as it is and write one row per size, with the price converted to rupees. Nothing is cleaned or rewritten.
2. **List the filters.** A small script reads the data and lists every value shoppers can filter by, such as colours, sizes, product types, lengths and fits. The chatbot may only use values from this list.
3. **Load.** The catalogue goes into Odoo (back office), Saleor (the shop, with product photos) and the new search index. Stock flows from Odoo through the sync we already run.
4. **Ask.** A shopper types in everyday words. The AI model works out what they mean, and the search index finds matches by meaning *and* by keyword.
5. **Answer.** The bot shows product cards for real products only. Prices and stock come from the data, never from the AI. The shopper clicks through to Saleor to buy.

### 1.2 The five facts that shape the design

1. **The data is already clean and rich.** Every product has a plain-text description (median 634 characters), an `ai_summary`, 15–20 tags, 1–8 images and about ten attribute fields (material, fit, style, pattern, length, silhouette, season, closure, best_for, care) filled on about 99% of products. All ids and SKUs are unique. So the Magento-era preprocessing and AI enrichment are **dropped** (D-04).
2. **The catalogue is 2,938 styles, 6,186 colourways and 20,766 variants**, already grouped: each product has `Color` × `Size` variants. No grouping logic is needed.
3. **The prism-sync product flow could not carry a fashion catalogue.** It created one Saleor product per SKU, dropped colour, size and attributes, and hard-coded the INR channels. So the catalogue was loaded **directly into Odoo and Saleor** (D-02, done 2026-12-08), and stock syncs through the existing stock flow. Since then, prism-sync has a **women branch** that carries later Odoo changes to the `women` channel in the loader's shape (D-20).
4. **The scale is small.** 6.2k colourway documents × 768 dimensions × 4 bytes ≈ 19 MB of vectors. One PostgreSQL instance handles it, and exact vector scans are affordable.
5. **Attribute values are free text, not a fixed vocabulary.** For example, colour has 716 distinct values ("Scarlet", "Gum Leaf", "Style A"), size has 82 ("One Size", "onesize", "OS", "XXL", "2XL", "38(US7)", "7", "8.5"), and material has 311 combinations ("Polyester, Spandex"). Filters therefore come from a **generated attribute schema** (D-11), and filter quality depends on how well the chatbot maps shopper words onto these values (R-06).

### 1.3 Decisions

Decisions D-01 to D-08 were made by the product owner on 2026-12-04; D-04, D-05, D-08, D-10, D-11 and D-18 were revised or added by the product owner on 2026-12-08 for the new dataset; D-20 and D-21 record what was built on 2026-12-08. D-22 to D-26 were decided by the product owner on 2026-12-10 for WP4, and D-07, D-12 and D-16 were revised the same day. The others are design decisions in this document, open for review.

| ID | Decision | Why |
|---|---|---|
| D-01 | POC first (a client demo), designed to grow into production. | The client needs a demo soon. Everything in the MVP is reused in production. |
| D-02 | Load products **directly into Odoo and Saleor** with a new loader. Do not use the prism-sync product flow for this catalogue. **Stock** keeps syncing Odoo → Saleor through the existing stock flow. | The product flow loses variants and attributes (§2.2). The stock flow works by SKU. |
| D-03 | **One product per style** (one dataset product), with Colour × Size variants from the dataset's options. This matches how live Saleor already models apparel (`SKU-AP…` products). | Saleor's product page shows colour and size selectors. One card per style is cleaner for shoppers. |
| D-04 | **No preprocessing and no AI enrichment.** Names, descriptions, attributes and tags are used exactly as the dataset has them. WP1 only flattens the JSON to one row per SKU and adds INR prices (`docs/specs/ingestion.md`). Only internal shipping tags (`Ship From Overseas`, `Ship from USA`, `livo-video`) are dropped. | The dataset is already clean, with AI-written attributes and descriptions on about 99% of products. |
| D-05 | Seed **fully random** synthetic stock in Odoo for the MVP: about 15% of variants get 0, the rest 1–12. The dataset's `in_stock` flag is ignored. The existing stock sync carries stock to Saleor. | The dataset has no stock quantities. The bot must not invent stock. |
| D-06 | Chatbot v1 does product search and recommendation only, as a web chat in the new storefront. No cart actions. | Keep v1 focused on retrieval quality. |
| D-07 | The search index lives in **PostgreSQL + pgvector**, in a new dedicated database `PRISM_Product_Search`. **Revised 2026-12-10:** a new database in an **existing** PostgreSQL, not its own container: PostgreSQL 18 on .26 for development, later the existing PostgreSQL on .173 (D-22). | Saleor's database (`postgres:15-alpine`) has no pgvector. One SQL engine for the index, the id map and filters. |
| D-08 | The women channel uses **INR**. Prices are converted per variant with a configurable USD→INR rate and retail rounding: `ceil(usd × FX / 100) × 100 − 1` (at the placeholder FX 88: $49.99 → ₹4,399). | The dataset prices are USD. All PRISM channels and the order flow are INR. |
| D-09 | Retrieve per **colourway**, show per **style**. Each colourway is one search document. Results are collapsed to one card per style, and the card opens the product page on the matched colour. | "Black dress" must find the black colourway of a style that also comes in white. |
| D-10 | **Pin one dataset snapshot and load it once.** The snapshot is commit `0ce98ce` (synced 2026-10-18), copied into `data/raw/livostyle/`. It is re-pulled only on purpose. After go-live, Odoo is the source of truth. | The upstream repo changes weekly. A pinned snapshot keeps counts, loads and eval labels stable. |
| D-11 | **Filters come from a generated attribute schema**, using the old POC's `csv_schema_generator.py` logic: each column of the catalogue file becomes `number_range`, `date`, `enum` (lower-cased value list, up to `enum_max_unique_values` = 800 distinct values) or free-text `string`. There is no hand-written taxonomy, colour-family map or size map. | Product-owner decision. It reuses proven code, and the filters always match the data. |
| D-12 | Embeddings: `BAAI/bge-base-en-v1.5` (768-dim), run locally on CPU with ONNX. bge-small and bge-m3 are compared in a Phase 1 spike. **Revised 2026-12-10 (D-23):** the model is **chosen by a test in WP4** among three local models: `google/embeddinggemma-2`, `Qwen/Qwen3-Embedding-0.6B` and `bge-base-en-v1.5` (baseline), run with sentence-transformers on CPU. No external embedding API. | Local models: no per-query network hop, no quota, shopper text stays on our servers. Newer small models (2025–2026) may beat bge-base; only a test on our queries shows it. |
| D-13 | Lexical retrieval for the MVP uses PostgreSQL's built-in full-text search (`tsvector` with weights + `pg_trgm` for typos). ParadeDB `pg_search` (true BM25) is a Phase 2 option if lexical metrics miss target. | RRF fuses ranks, not scores, so ts_rank vs BM25 matters little at 6k short documents. No extra extension, and no licence question (ParadeDB is AGPL). |
| D-14 | Query understanding happens in an **LLM tool call with a strict schema** built from the attribute schema (enum value lists, number ranges), followed by a server-side validator. An explicit `active_filters` session state handles follow-up questions. | One mechanism covers parsing, follow-ups and clarification. The validator stops invalid filters. |
| D-15 | **Grounded answers.** The LLM returns `{reply, featured_ids}`, and `featured_ids` must be a subset of the search results. Product cards (name, price, sizes, stock) are drawn from index data, not LLM text. Free text must not state prices or stock. | It is impossible to show an invented product or an invented price. |
| D-16 | Stock reaches the index from Odoo with a read-only SQL query every 2 minutes, as a payload-only update. A live Saleor availability check runs for the cards shown. **2026-12-10:** the query uses prism-sync's read-only DSN (D-26); the interval is configurable and jobs run by hand during development. **2026-12-11:** the interval is **30 minutes** (`SEARCH_STOCK_EVERY_MINUTES` in `.env`). | Fresh enough for filtering, exact for what the shopper sees. |
| D-17 | Exclude the women catalogue from Odoo's `product_sync` cron with a category filter. **Deployed for the load, then superseded by D-20** (the parameter `exclude_categ_id` = 22 stays as a fallback and only applies while D-20's parameter is unset). | Without it, the cron adopts the directly-loaded variants by SKU and lists them in the `online`/`social` channels (§2.2). |
| D-18 | Load **all 2,938 products**: clothing, jewellery, clothing accessories, shoes and bags. | A full women's store, as the Magento plan had. |
| D-19 | An enum filter may hold **several listed values, combined with OR**. The chatbot selects every listed value that names what the shopper said ("red" → red, scarlet, burgundy…; "XXL" → 2xl, xxl). This relaxes the old POC's "literal values only" rule (§5.3). | Without it, free-text values make filters miss most matches. Measured by the value-mapping metric (§10.2). |
| D-20 | **Women product sync (built 2026-12-08).** With the Odoo parameter `prism_sync.product_sync.women_categ_id` = 22 (`All / Women`), `product_sync` emits women products with banner `women`, the `women` channel only, their `W *` attributes and `product_ref` (the Saleor `externalReference`). prism-sync's `women_products.py` handler builds them like the loader; known SKUs get name and price updates; archived SKUs leave the `women` listing. A women payload with any other channel is dead-lettered. prism-sync `main` commit `c238cdc`. | Odoo stays the source of truth after the load (D-10) without a separate publisher for basic changes. Gaps: a per-size/colour `price_extra` edit does not trigger the sync; images, attributes and category of known products are not updated (§12.1 R-10). |
| D-21 | **Women stock lives in the existing warehouse S010 "PRISM Online Store"** (Saleor `prism-central-dc`, now also in the `women` channel), shipping zone India, "Standard Delivery" at ₹0 in `women` (answers OQ-03). There is no `WOMEN-WH`. | User decision at the Phase 2 plan step: reuse, not a new warehouse. Consequence: women stock is identified by product (category `All / Women`), not by warehouse (§7.4). |
| D-22 | **WP4 hosts (2026-12-10).** The index is developed on **.26** (172.27.133.26) and later moved to **.173**. Both read Saleor and Odoo on .76. `PRISM_Product_Search` is a new database in each host's existing PostgreSQL. Index jobs run by hand for now (a foreground `watch` command); cron or systemd is decided at the move. | User decision (answers OQ-05). |
| D-23 | **Embedding model by test (2026-12-10).** WP4 runs EmbeddingGemma 2, Qwen3-Embedding-0.6B and bge-base on 30–50 reviewed test queries (with and without the description) and keeps the best by hybrid NDCG@10, within a CPU latency cap (`docs/specs/search_index.md` §7). **Result 2026-12-11: `google/embeddinggemma-2`, description included** (hybrid NDCG@10 0.687 vs Qwen3 0.644, bge-base 0.631; query p95 74 ms; `docs/specs/search_index.md` §7.3). Hybrid (dense + keyword, RRF) is kept although Gemma alone ties it, to protect SKU and exact-name lookups. | User decision. CPU-only hardware (.26: i5-8400, no GPU). |
| D-24 | **Embedded text = every descriptive field (2026-12-10):** title, product type, category, colour, AI summary, **description**, the attributes in words, best_for, care and **tags**. Tags are in the embedding and the keyword index, **never a filter** (3,122 free values). The model test confirms the description helps. | User decision. All fields together are ~320 tokens (max ~460), within every candidate model's limit. |
| D-25 | **The index follows the shop; the card price is the Saleor price (2026-12-10, answers OQ-09).** The index starts from `catalog.csv` + `id_map.csv`. A shop sync reads the Saleor `women` channel (nightly for now, configurable) for new, renamed and removed products and prices. Products added in Odoo are indexed with the text Saleor has. Prices are the Saleor `women` prices (what checkout charges). Odoo/Saleor price differences are reported, not fixed (OQ-10 stays open). | User decision. The chat links to Saleor, so it must match what Saleor sells and charges. |
| D-26 | **Access from .26/.173 (2026-12-10).** Saleor is read through its **public** GraphQL API (no token; women products are public). Odoo stock is read with **prism-sync's existing `ODOO_RO_DSN`** (login `odoo_rw`, which has write rights, R-16), copied into `.env` by the user; every session is opened read-only. `id_map.csv` is **copied from .76**. | User decision. No write credentials on the index hosts. |

### 1.4 How this differs from the PRD

This table compares with PRD **v1.0** (the PDF). **PRD v2.0 (`docs/prd/requirements.md`, 2026-12-10) has been rewritten to match this design**, and its §8 lists the same changes from the product side.

| PRD v1 says | This design | Reason |
|---|---|---|
| 67,000 products (client catalogue) | Open dataset: 2,938 styles, 6,186 colourway documents, 20,766 variants | Data source changed on 2026-12-08 (§4.1). |
| Qdrant recommended (Option A) | PostgreSQL + pgvector (Option B) | D-07. |
| BM25 index | Built-in full-text search for the MVP, BM25 (ParadeDB) as an option | D-13. |
| Search latency < 200 ms | Search API p95 < 300 ms with the reranker, < 150 ms without. The chat turn has its own budget (§9). | The PRD covers search only. A chat turn includes LLM calls. |
| Summary card from title, brand, description | Card from name, image, colour, price and sizes. There is no brand to show (the vendor field is the same supplier on every product). | §4.1. |
| Fine-tune embeddings after 50k interactions | Kept as Phase 3, optional | Same. |

---

## 2. Current landscape and constraints

### 2.1 Systems

| System | Role for this project | Notes |
|---|---|---|
| Odoo 17 CE | Source of truth for products, prices, stock and warehouses (PRISM ownership rule). | Writes go through XML-RPC so Odoo business logic runs; reads use read-only SQL (`ODOO_RO_DSN`). |
| Saleor 3.23 | Storefront catalogue, channels, product pages, checkout. | Live: 37 product types (apparel types have `colour` + `size` variant attributes). Categories: Electronics, Apparel, FMCG, Sporting Goods, Home & Garden. Channels: `online` (22.9k products), `social`, `outlet`, `fmcg`, `store-pickup`, all INR, and since 2026-12-08 **`women`** (2,938 products, settings copied from `online`). |
| prism-sync | Async Odoo ↔ Saleor sync through outbox → relay → ingress → RabbitMQ → workers. | We use its **stock** flow, its **order** flow (`women` → Odoo team 1 / pricelist 1 in `deploy/order-worker.json`, tested: Saleor #352056 → Odoo S351981), and its new **women product** branch (D-20). |
| Saleor Paper storefront (Next.js 16) | Shopper UI. | Women deployment live at `http://172.27.133.76:8302/` (`/opt/prism-storefront`, branch `feat/women-storefront`, systemd `prism-storefront-women`, `.env.women`) with a per-channel navbar (Women menu only on 8302). It has a swappable search provider (`src/lib/search/saleor-provider.ts`). No chat widget yet. |
| Retail Shared MCP server | Hosts MCP tools (enrichment, voice commerce, promo intelligence), with JWT and per-agent tool grants. | Not used in v1 (no AI enrichment). A `search_catalog` tool is added in Phase 3. |
| PRISM voice backend | LangGraph agent for voice ordering, with Redis session, Langfuse tracing and reply guards. | Its patterns are reused for the chat service (§8.6). |
| LiteLLM gateway | The LLM endpoint for all PRISM services (`LLM_MODEL=claude-haiku-4.5` today). | Model choice in §8.6 and §9. |

### 2.2 What the prism-sync product flow did, and why we bypassed it

> **Status 2026-12-08:** handled. The D-17 exclusion was deployed before the Odoo load (no women SKU reached `online`/`social`; checked by `verify`), and was then superseded by the women product branch (D-20). The analysis below is kept as the reason for D-02.

The local copy is `Sync_layer_Saleor_odoo/prism-sync` on branch `develop`.

- **One Saleor product per SKU.** `handlers/products.py` creates a product and then a variant with `"attributes": []`. A style in 4 colours × 5 sizes becomes 20 products with the same name, and size or colour cannot be filtered. Note that `docs/GUIDE.md:98-108` claims template → product, which the code does not do.
- **Attributes are dropped.** `ProductPayload.attributes` is collected (`product_sync.py:59-63`) and then ignored by the worker. `schemas.py:87-97` allows only `dict[str, str]`, rejects unknown fields (`extra="forbid"`), and carries `price_inr` only.
- **Channels are hard-coded.** `product_sync.py:68-70` lists `online`, `social`, and `outlet` at 85%. Every product is listed in every priced channel, and nothing is ever unlisted.
- **No images, metadata, SEO fields or deletes.**

**The risk this creates for D-02.** The `product_sync` cron scans every `product.product` changed since its watermark (`product_sync.py:42-45`). If we load the women catalogue into Odoo, the next cron run emits a product message for every SKU. The worker finds the existing Saleor variant by SKU, adopts it, overwrites the description, and adds `online` and `social` channel listings. **D-17 adds a category exclusion to `product_sync.py` before loading.** Check on the server how the existing `SKU-AP…` catalogue coexists with this cron (WP0).

**Why stock works without the product flow.** `handlers/stock.py:167-173` looks up `variant_map` first and then falls back to a Saleor SKU lookup, so directly-loaded variants receive stock. One catch: stock that arrives *before* the Saleor variant exists is kept as pending, and the sweep only applies it once the SKU is in `variant_map`. So **the loader creates Saleor variants first and seeds Odoo stock after** (§6.5).

### 2.3 Reuse map

| Status | Item | Path |
|---|---|---|
| Reuse as-is (logic) | Attribute schema generator: number_range / date / enum / string typing, lower-cased enum values. Settings move from `.env` into `config.json` (D-11). | `poc1_virtual_shopping_bot/scripts/pipeline/csv_schema_generator.py` |
| Reuse with changes | Filter-extraction rules (explicit values only, lower case, enum values only for their own attribute, number-range operator mapping such as "under X" → `$lte`). They move into the `search_products` tool description (§8.4). | `poc1_virtual_shopping_bot/src/infrastructure/prompts/prompts.md` (`EXTRACT_ATTRIBUTES_PROMPT`) |
| Reuse as-is | Logger set-up and CSV helpers | `src/common/logging_setup.py`, `src/common/files.py` (this repo) |
| Reuse as-is | Saleor GraphQL client; GraphQL retry and batching; **image download and upload** | `mcp_server/voice_commerce/saleor.py`; `PRISM_GROCERY_VOICE_POC/scripts/saleor_image_upload.py` |
| Reuse as-is | LangGraph loop, Redis session (TTL 1800 s, 8 turns), Langfuse tracing with PII masking, claim and leak guards, eval harness | `prism_voice_backend/app/agent.py` (`build_graph`, L83), `session.py`, `tracing.py`, `claims.py` (L58), `leaks.py`, `evals/run_evals.py` |
| Reuse as-is | MCP tool registration and per-agent grants (Phase 3 voice tool) | `mcp_server/server.py` (`REGISTRARS`, L14), `config.py` (`TOOL_ACCESS`, L27) |
| Reuse with changes | Odoo `product_sync` cron (add exclusion) | `prism_saleor_connector/models/product_sync.py` |
| New | Dataset load (flatten + schema), Odoo + Saleor loader, indexer, search API, chat service, chat widget, eval set | §14 |
| Not used | Magento-era preprocessing (CSV normaliser, variant grouping, the deleted `src/preprocessing/`) | — |
| Not used | `product_enrichment` (no AI enrichment in this design) | `retail_shared_mcp/mcp_server/product_enrichment/` |
| Not used | Existing voice `search_products` tool. It relies only on Saleor's built-in search with grocery rules. | `mcp_server/voice_commerce/search.py` |
| Not used | Old ChromaDB POCs (except the schema generator and prompt rules above) | `Backend_Retail_GenAI_Cyb_v1`, `retail_poc_final` |

---

## 3. Architecture overview

### 3.1 Components

```mermaid
flowchart LR
  subgraph OFF["Offline catalogue pipeline (run on demand)"]
    DS[("Livostyle dataset<br/>products.json<br/>pinned commit")] --> WP1["WP1 Dataset load<br/>flatten, ₹ price,<br/>generate schema"]
    WP1 --> CAT[("catalog.csv<br/>attribute_schema.json")]
    CAT --> LOAD["WP3 Loader"]
  end

  LOAD -->|"XML-RPC: templates, variants,<br/>attributes, stock seed"| ODOO["Odoo 17"]
  LOAD -->|"GraphQL: products, variants,<br/>images, women channel listings"| SAL["Saleor 3.23"]
  ODOO -->|"existing stock sync + women product sync (D-20)<br/>outbox, relay, RabbitMQ, workers"| SAL

  CAT --> IDX["WP4 Indexer"]
  LOAD -->|"id_map.csv: SKU to Saleor/Odoo ids, slugs"| IDX
  ODOO -->|"read-only SQL, every 30 min:<br/>free stock per SKU"| IDX
  SAL -->|"public API, nightly:<br/>names, prices, images,<br/>new/removed products"| IDX
  IDX --> SDB[("PRISM_Product_Search DB<br/>search schema:<br/>pgvector + full text")]

  subgraph ONLINE["Online path"]
    SF["Storefront (Next.js)<br/>chat widget"] -->|"/api/chat proxy (SSE)"| CHAT["WP6 Chat service"]
    CHAT -->|tool call| API["WP5 Search API"]
    CAT -.->|"tool schema<br/>(filter values)"| CHAT
    API --> SDB
    CHAT --> LLM["LiteLLM gateway"]
    CHAT --> RDS[("Redis<br/>session")]
    CHAT -->|"live availability<br/>for shown cards"| SAL
  end
  SF -->|"product pages, cart, checkout"| SAL
```

| Component | Runtime | Responsibility |
|---|---|---|
| Dataset load (WP1) — **done** | Python CLI (pandas), `src/ingestion/` | `products.json` → `catalog.csv` (one row per SKU, INR prices) + `attribute_schema.json`. No cleaning, no AI (`docs/specs/ingestion.md`). |
| ~~Enrichment (WP2)~~ | — | **Removed** (D-04). The number is kept so the other WP numbers stay stable. |
| Loader (WP3) — **done** | Python CLI, idempotent, `src/shop_load/` | Wrote the catalogue file to Saleor (GraphQL, with images) and Odoo (XML-RPC), seeded stock, wrote `id_map.csv` (`docs/specs/shop_load.md`). Later Odoo changes reach Saleor through D-20. |
| `PRISM_Product_Search` DB | PostgreSQL + pgvector, a new database in an existing PostgreSQL (18 on .26 for development, later .173; D-22) | Search schema, id map, search logs. |
| Indexer (WP4) | Python CLI, `src/documents/`, `embeddings/`, `vectordb/`, `retrieval/`, `sync/`, `evaluation/` (full build, versions and swap, stock refresh, shop sync, query tool, verify, watch, model test; `docs/specs/search_index.md`) | Builds colourway documents from the catalogue file + id map + Saleor (names, prices, images, new products) + stock, embeds changed ones (by content hash), refreshes stock every 2 min, syncs from the shop nightly (D-25). |
| Search API (WP5) | FastAPI, internal only | Hybrid retrieval, filters, RRF, optional rerank, business rules, collapse to style, lookups. |
| Chat service (WP6) | FastAPI + LangGraph, SSE | Conversation, query understanding through a tool call, grounded replies, guards, session state. |
| Chat widget (WP7) | Next.js component + API route | UI. Streams replies, renders product cards, proxies to the chat service. |
| Eval harness (WP8) | Python | Golden queries, metrics, ablations, latency and cost reports. |

### 3.2 End-to-end data flow (dataset → chat answer)

1. **Dataset load (WP1).** `products.json` from the pinned snapshot is flattened to one row per SKU, prices are converted to INR, and the attribute schema is generated from the result (§4, §5, `docs/specs/ingestion.md`).
2. **Load (WP3).** The loader writes Saleor first (products, variants, images, women channel listings), then Odoo (templates, variants, attributes), then seeds random Odoo stock. The existing stock sync then pushes stock to Saleor (§6).
3. **Index (WP4).** The indexer builds one document per colourway from the catalogue file + the id map + the Saleor `women` channel (names, prices, images, products added later) + stock, embeds it, and writes `search.colourway_doc` (§7).
4. **Chat turn.** The shopper sends a message. The chat service calls the LLM with a `search_products` tool whose filter fields come from the attribute schema. The LLM returns a query and filters, which the server validates against the schema. The search API runs hybrid retrieval. Cards from index data stream to the widget. The LLM writes a short grounded reply that may only reference the returned products. A live Saleor stock check updates card badges (§8).

### 3.3 One chat turn

```mermaid
sequenceDiagram
  participant U as Shopper (widget)
  participant C as Chat service
  participant R as Redis
  participant L as LLM (LiteLLM)
  participant S as Search API
  participant DB as PRISM_Product_Search
  participant SA as Saleor
  U->>C: message (SSE)
  C->>R: load session (history, active_filters, last_results)
  alt message is a SKU (15 digits)
    C->>S: lookup(code)
  else natural language
    C->>L: call 1: history + state + search_products tool schema
    L-->>C: tool_use search_products(query, filters, mode)
    C->>C: validate and normalise filters, merge with active_filters
    C->>S: search(query, filters)
  end
  S->>DB: one SQL: dense + full-text with filters, RRF
  DB-->>S: colourway hits
  S-->>C: style cards (collapsed, ranked)
  C-->>U: event "products" (cards from index data)
  par
    C->>L: call 2: write reply from these cards only
  and
    C->>SA: quantityAvailable for the shown variants
  end
  L-->>C: reply text + featured_ids
  C->>C: guards: featured_ids subset of results, no price or stock claims, no leaks
  C-->>U: event "reply" (streamed) + stock badges
  C->>R: save session
```

---

## 4. Source dataset and dataset load (WP1)

### 4.1 Data audit (measured 2026-12-08 on commit `0ce98ce`)

| Fact | Value | Consequence |
|---|---|---|
| Source | [Livostyle Women's Fashion Catalog — Open Data](https://github.com/arturayupov/womens-fashion-catalog-open-data), a weekly export of a US Shopify store. MIT licence. Files: `products.json` (30 MB), `products.parquet`, `collections.json` (161 collections), `stats.json`, `thumbnails/` (200×200). | Pin one commit (D-10). Only `products.json` is used. |
| Products / variants | 2,938 products, 20,766 variants. Product ids, handles and SKUs are all unique. SKUs are 15-digit numbers. | No deduplication. The exact-code fast path matches 15 digits (§8.3). |
| Colourways | 6,186 (product + colour). 1,864 products come in 1 colour, 1,074 in 2–6. | 6,186 search documents. |
| Variant options | Always `Color` and `Size` | Colour × Size variants map directly to Saleor and Odoo (D-03). |
| Assortment (category level 2) | Clothing 2,302; Jewellery 325; Clothing Accessories 239; Shoes 53; Handbags 10; Handbag accessories 9. 74 category leaves, 273 `product_type` values (Dress 558, Ring 169, Top 131, Sweater 106…). | All loaded (D-18). The Saleor/Odoo category tree comes from the category path (§6.2). |
| Text | Plain-text description on every product (median 634 characters, no HTML); `description_html`; `ai_summary` (1–2 sentences) and a FAQ on 2,936 products; 15–20 tags per product after the 3 internal tags are dropped. | Rich text for embeddings and full text. No text clean-up. |
| Attributes (metafields) | Filled on about 99%: `material` (311 distinct), `fit` (27), `style` (178), `pattern` (95), `length` (24), `silhouette` (237), `season` (18), `closure` (76), `best_for` (903), `care`. Free text, mixed spelling ("Full length" / "Full-length", "Spring, Summer" / "Spring/Summer"). No neckline or sleeve field; these appear in tags ("v-neck", "long sleeve", "boat neck"). | Used as they are. They become filters through the generated schema (§5). |
| Colours / sizes | 716 colour names after lower-casing ("Black" 2,939 variants, "Scarlet", "Gum Leaf", "Style A"); 82 size labels after lower-casing (S/M/L/XL, "2XL" and "XXL", "One Size" / "onesize" / "OS", shoes "38(US7)", numeric 0–15 incl. halves, "16W"; the old generator's 63 left the 19 numeric sizes out). | Enum filters from the data. No colour-family or size map (D-11). |
| Prices | USD, $8.99–$498.99 per variant, median $43.99. 86 products have different prices per variant (82 after ₹ rounding; in each the price depends on size only or colour only). No compare-at (sale) prices. | Per-variant INR price (D-08). There is no `on_sale` flag. |
| Stock | `in_stock` flag only (15,839 true, 4,927 false) | Ignored. Random stock seed (D-05). |
| Reviews | Rating and count on every product (mean rating 4.78) | Display field and a number-range filter ("rated 4.5+"). |
| Images | 14,102 image URLs on the Shopify CDN (1–8 per product, with alt text; `images[0]` is the featured image; 2,719 alts name a variant colour) plus `featured_image_url`. 200×200 thumbnails in the repo. | Product photos on cards and product pages. The loader downloads each image once and uploads it to Saleor (§6.2). |
| Vendor | The same supplier on every product | No brand filter. |
| Noise | Shipping and internal tags: every product has one shipping tag ("Ship From Overseas" 1,872, "Ship from USA" 1,066), "livo-video" on 200; a few supplier codes in tags | The three shipping/internal tags are dropped in WP1. The rest is left as is. |

### 4.2 What WP1 does

WP1 is specified in full in `docs/specs/ingestion.md`. In short:

1. Read `data/raw/livostyle/products.json` from the pinned snapshot.
2. Flatten to **one row per variant** (20,766 rows) with the column mapping in `config/ingestion.json`. Every product field repeats on each of its variant rows.
3. Add `price_inr = ceil(price_usd × FX / 100) × 100 − 1` (D-08).
4. Write `data/processed/catalog.csv`.
5. Generate `data/processed/attribute_schema.json` from the CSV (§5).
6. Run the checks: counts, unique SKUs, prices, required fields, schema shape and repeatability.

### 4.3 What is deliberately not done

- No rows are deleted, and no values are fixed or re-cased. Values keep the dataset's spelling, for example `BLACK`, `onesize` and `Full-length`.
- No grouping or deduplication. The dataset is already grouped and has no duplicates.
- No AI enrichment and no rewritten text (D-04).
- `in_stock`, `collections.json`, the FAQ and the thumbnails are not used in v1.

---

## 5. Attribute schema and filters (no AI enrichment)

### 5.1 Policy

- **No enrichment (D-04).** The dataset's attributes, tags and text are the only product knowledge. Nothing is extracted, inferred or rewritten.
- **Filters come from the data (D-11).** WP1 generates the attribute schema with the logic of the old POC's `csv_schema_generator.py`. The chatbot's `search_products` tool is built from it (§8.4), and the search index stores the same lower-cased values (§7).

### 5.2 How the schema is generated

- `document_columns` (title, description, ai_summary, tags, care) and `skip_columns` (ids, URLs, dates, `price_usd`) are left out.
- Every other column of `catalog.csv` is typed from its values:
  - only numbers → `number_range` with operators `$eq $lt $gt $gte $lte`;
  - only dates → `date`;
  - text with at most `enum_max_unique_values` distinct **lower-cased** values → `enum` with the sorted value list;
  - otherwise → `string` (free text).
- `enum_max_unique_values` is **800**. The old default of 50 would turn colour, size, product type and category into free text, so they could not be filtered.
- One change from the old generator: numeric-looking values in a text column stay in the enum list, so ring and shoe sizes (`7`, `8.5`) can be filtered (size: 82 values, not 63; decision 2026-12-08).

Result on the pinned snapshot:

| Column | Type | Distinct values | Level |
|---|---|---|---|
| `price_inr`, `rating`, `review_count` | number_range | — | variant / style |
| `color` | enum | 716 | colourway |
| `size` | enum | 82 | variant |
| `product_type` | enum | 270 | style |
| `category` | enum | 72 | style |
| `material` | enum | 311 | style |
| `silhouette` | enum | 237 | style |
| `style` | enum | 178 | style |
| `pattern` | enum | 95 | style |
| `closure` | enum | 76 | style |
| `fit` | enum | 27 | style |
| `length` | enum | 24 | style |
| `season` | enum | 18 | style |
| `best_for` | string | 903 | style |

The enum value lists total about 2,100 values, roughly 8–10k tokens in the tool schema. It is static, so prompt caching covers it (§9).

### 5.3 How shopper words reach filters

The filter-extraction rules from the old POC (`EXTRACT_ATTRIBUTES_PROMPT`) carry over into the tool description:
- Extract only attributes the shopper actually stated.
- Use lower case.
- Use a value only for its own attribute.
- Map numbers with fixed operators ("under ₹3,000" → `price_inr: {"$lte": 3000}`).

One change is needed, because the values are free text rather than a fixed vocabulary.

**D-19 (design, open for review): an enum filter may hold several listed values, combined with OR.** The model selects every listed value that names what the shopper said:
- "red" → `["red", "scarlet", "burgundy", "deep red", "wine red", …]`
- "XXL" → `["2xl", "xxl"]`
- "one size" → `["one size", "onesize", "os"]`
- "cotton" → `["cotton", "cotton, polyester", "cotton, spandex", …]`

The server drops any value that is not in the schema. Without D-19, "red" would match only the literal value "red" and hide every scarlet or burgundy dress. Whether D-19 holds up is measured in the eval (§10, R-06).

### 5.4 Known limits

| Limit | Effect | Mitigation |
|---|---|---|
| Spelling variants are separate enum values ("full length" / "full-length", "spring, summer" / "spring/summer") | A filter can miss some of them | D-19 multi-value selection; the eval measures filter recall per attribute |
| Compound values ("polyester, spandex", "boho, casual") | A one-word request must list every compound value that contains it | D-19; the words are also in the lexical and embedded text, so the hybrid search still finds them when no filter is set |
| No neckline or sleeve attribute | "V-neck" and "long sleeve" cannot be hard filters | Tags and descriptions mention them, so lexical and semantic retrieval cover them |
| Odd colour names ("style a", "color") | They never match a colour filter | Product images and descriptions show the colour; there is no fix in v1 |
| Large enum lists in the prompt | More input tokens per turn | Prompt caching (§9); OQ-08 asks whether to raise or lower the threshold |

### 5.5 Image search later

The dataset includes images, so image search is possible later without new data. A nullable `image_embedding` column is reserved in the index (§7.2), and an image retriever can be added as a third list in RRF (Phase 3).

---

## 6. Loading into Odoo and Saleor, and stock

### 6.0 As built (2026-12-08)

WP3 ran on .76 as specified in `docs/specs/shop_load.md`; `verify` passed 20/20 (`docs/runs/phase_2/phase_2_verify_20261208_224446.md`). Where the result differs from the design in §6.1–§6.5, this table wins:

| Topic | As built |
|---|---|
| Warehouse, zone (OQ-03) | Existing Odoo **S010** "PRISM Online Store" ↔ Saleor **`prism-central-dc`** (added to `women`); shipping zone **India**, "Standard Delivery" at ₹0 in `women` (D-21). No `WOMEN-WH`. |
| `women` channel | INR, country IN, settings copied from `online`; product types use tax class "India GST (included in price)" |
| Attribute values | Values that differ only by case or punctuation are merged to one value per slug, named with the most frequent spelling (`Silver`, not `SILVER`): 709 colours, 80 sizes, 309 materials … `catalog.csv` keeps the original text. Same names in Odoo. |
| Odoo attributes | Separate `W Colour`, `W Size` (variant) and `W Material` … `W Closure` (no_variant), not the shared `Colour`/`Size` |
| Odoo keys | Category `All / Women` = id **22**; templates carry external id `prism_women.tmpl_<product_id>`; variants `default_code` = SKU; 457 non-existent combinations removed |
| Images | 14,102 uploaded to Saleor media; 2,719 colour-matched images also assigned to their colour's variants |
| Slugs | Product slug = dataset handle; 0 clashes (the `-w` rule was not needed) |
| ID map | `data/processed/id_map.csv` on .76 (not committed); copied to the WP4 host by the user (D-26), where WP4 loads it into `search.id_map` |
| Stock | Seeded per SKU with a fixed seed (3,159 SKUs at 0, the rest 1–12) in S010; the stock worker carried it to `prism-central-dc` |
| After the load | D-17 superseded by D-20 (women product sync). Women orders → Odoo team 1 / pricelist 1. |

### 6.1 Load order

1. Run `product_sync` exclusion first (D-17). Change the domain in `product_sync.py` to skip templates under the women root category (the category id comes from an `ir.config_parameter`). Odoo must be restarted, and the owner does the restart.
2. Set up Saleor: the category tree, the attributes, the product types, the `women` channel, the warehouse and the shipping zone.
3. Write products and variants to Saleor, listed in the `women` channel only, then upload their images.
4. Write the matching templates, variants and attributes to Odoo.
5. Seed random Odoo stock in the women warehouse.
6. The existing stock sync carries stock to Saleor. Directly-loaded variants are found by SKU (§2.2).
7. Build the index (§7).

Every step is idempotent. Re-running it upserts by key (SKU, `externalReference`, Odoo `default_code`) and never duplicates.

### 6.2 Saleor model

| Object | Design |
|---|---|
| Channel | `women`, currency INR, default country IN, warehouse `prism-central-dc` (as built, D-21), shipping zone India |
| Warehouse | The existing `prism-central-dc`, `externalReference` = Odoo code `S010` (the stock worker links warehouses by this; `handlers/warehouses.py`) |
| Category tree | Root **Women**, then the dataset's `category_path` below "Apparel & Accessories" (for example Women → Clothing → Dresses; Women → Jewelry → Rings). 74 leaves. |
| Product types | `Women's Apparel` (category level 2 = Clothing), `Women's Footwear` (Shoes), `Women's Accessories` (Jewelry, Clothing Accessories, Handbags…). All three have the variant attributes `w-colour` and `w-size`. Women-specific attributes keep 716 fashion colours out of the shared `colour` attribute. |
| Variant attributes | `w-colour` (selection, the dataset colour as written), `w-size` (selection, the dataset size as written, sorted by a fixed order: XS…6XL, then numbers, then the rest) |
| Product attributes (filterable in storefront) | One dropdown attribute per style-level enum in the schema: `w-material`, `w-fit`, `w-style`, `w-pattern`, `w-length`, `w-silhouette`, `w-season`, `w-closure`, with the dataset values as written (D-04) |
| Product | Name = dataset `title`. Description = dataset `description` as EditorJS paragraphs. `externalReference` = dataset `product_id`. Slug = dataset `handle`. Metadata: `source_commit`, `source_handle`. |
| Variant | `sku` = dataset SKU; name like "White / One Size"; `trackInventory` true; `externalReference` = SKU. Channel listing in `women` with the variant's `price_inr`. |
| Media | Every image in `image_urls`, in dataset order (the featured image first), with the dataset alt text. Each image is **downloaded once and uploaded** to Saleor (`productMediaCreate` with a file upload, the `saleor_image_upload.py` pattern), so the shop does not depend on the source CDN (R-02). About 14.1k images. |
| API | `productBulkCreate` (with variants and channel listings) in chunks of about 20 products, using the retry and backoff pattern from `saleor_image_upload.py`. Fall back to single mutations if the bulk input limits are too tight (check in WP0). An app token needs `MANAGE_PRODUCTS`, `MANAGE_PRODUCT_TYPES_AND_ATTRIBUTES`, `MANAGE_CHANNELS` and `MANAGE_SHIPPING`. |

### 6.3 Odoo model

| Object | Design |
|---|---|
| Category | `All / Women / <category path below "Apparel & Accessories">`. `All / Women` is also the D-17 exclusion root. |
| Variant attributes | `W Colour` and `W Size` (`create_variant = always`) |
| Descriptive attributes | material, fit, style, pattern, length, silhouette, season, closure become `create_variant = no_variant` attribute lines with one value each (the dataset string as written). Native, no addon needed. |
| Template | `name`, `list_price` (the lowest variant `price_inr`), `categ_id`, `description_sale` (dataset description), `sale_ok`, `detailed_type = product` (storable, so stock can be seeded) |
| Per-variant prices | 86 products have different prices per variant. Where the price depends on size or colour, the loader sets `price_extra` on that template's attribute value (`product.template.attribute.value`). It then checks that every Odoo variant price equals `price_inr` and logs any mismatch. |
| Variants | Odoo creates every Colour × Size combination. **The loader removes combinations that do not exist in the source** (for example Black/3XL when Black comes only in S–XL), then checks that the Odoo variant count equals the source count. It sets `default_code` = dataset SKU on each variant. |
| API | XML-RPC `create` with lists of values in chunks of about 50 templates. Check `limit_time_real` and the worker count before the bulk run (WP0). |

### 6.4 ID map

`search.id_map(sku, product_id, colourway_key, odoo_template_id, odoo_product_id, saleor_product_id, saleor_variant_id, saleor_slug, loaded_at, source_commit)` in `PRISM_Product_Search`. `colourway_key` = `product_id` + `--` + the lower-cased colour. The loader wrote it as `data/processed/id_map.csv` (on .76); WP4 creates the table and loads the file, and the indexer reads it. It is also the reconciliation source for drift checks.

### 6.5 Stock seeding (D-05)

- Odoo warehouse S010 (as built, D-21), with stock in `S010/Stock`, applied as an inventory adjustment (`stock.quant` with `inventory_quantity`, then `action_apply_inventory`) in chunks.
- Distribution: **fully random** with a fixed seed, so re-runs give the same numbers. About 15% of variants get 0, so out-of-stock behaviour can be tested; the rest get 1–12. The dataset's `in_stock` flag is ignored.
- Seed every SKU, and only after the Saleor variants exist. The `stock_sync` cron (every 2 min) emits per SKU and warehouse, and the stock worker sets Saleor stock.
- Check: 30 minutes after seeding, Saleor `quantityAvailable` equals the Odoo free quantity for a random sample of 200 SKUs.

---

## 7. Ingestion and indexing

### 7.1 Search document

**One document per colourway (D-09).** 6,186 documents.

| Part | Content |
|---|---|
| **Embedded text** (dense) | **Every descriptive field (D-24):** title + product type + category + colour + `ai_summary` + **description** + the attributes in plain words (length, fit, silhouette, pattern, material, style, season, closure, best_for, care) + tags. Measured in WP4: at most 731 tokens (EmbeddingGemma 2 tokenizer), median about 1,270 characters. For products added in Odoo, the same template is filled from Saleor (no summary or tags; product type left empty, `docs/specs/search_index.md` D-18); a new colour of a catalogue product copies that product's text. Example (before D-24, without the description): *"Ruffle Hem High-Low Midi Dress with 3/4 Sleeves – Plus Size. Dress. Colour: Burgundy. A plus size midi dress with a boat neck, 3/4 sleeves, ruffle hem and high-low hemline, made from 95% polyester and 5% spandex… Length: midi. Fit: regular. Silhouette: A-line. Pattern: abstract. Material: polyester, spandex, velvet. Style: cocktail, elegant. Season: all-season. Best for: everyday, date night, events. Tags: boat neck, cocktail party, holiday party…"* |
| **Lexical text** (full text, weighted) | A: title, product type. B: colour, attribute values, tags. C: `ai_summary`, description, best_for and care text. Tags are search text here and in the embedding, never a filter (D-24). |
| **Filter attributes** (not embedded) | `attrs` (JSONB): every enum column of the attribute schema at style or colourway level (product_type, category, color, material, fit, style, pattern, length, silhouette, season, closure), lower-cased exactly as in the schema. Plus typed columns `price_inr`, `rating`, `sizes[]`, `sizes_in_stock[]` (lower-cased), `in_stock`, `created_at`. |
| **Display payload** | product_id, Saleor name and slug, image **path** (Saleor media; the host comes from `SALEOR_MEDIA_BASE_URL`, so a new domain needs no re-index, OQ-07), variant ids and Saleor prices by size (D-25), colour count of the style, rating |
| **Exact lookup** | SKUs[] (GIN), used for the code fast path |

No chunking is needed: every document fits the 1,024-token window the indexer uses.

### 7.2 Index schema (sketch)

> **As specified for WP4 (2026-12-10):** the full DDL is in `docs/specs/search_index.md` §4.2. Differences from this sketch: one table per index version (`colourway_doc_v<N>`) behind the view; `embedding` has the chosen model's dimension (768, or 1024 for Qwen3-0.6B); `image_path` instead of `image_url`; added `source` (`catalog`/`shop`), `price_max_inr`, `variant_prices`, `colour_count`, `review_count`, `saleor_updated_at`; plus `search.id_map`, `search.embedding_cache` and `search.index_version`. **As built (2026-12-11):** `embedding` is stored inline (`SET STORAGE PLAIN`, not TOAST), and the view is swapped by `swap --version N` after the user's OK.

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE search.colourway_doc (
  doc_id            text PRIMARY KEY,          -- colourway_key
  product_id        text NOT NULL,             -- dataset product id (the style)
  saleor_product_id text NOT NULL,
  saleor_slug       text NOT NULL,
  name              text NOT NULL,
  colour_name       text NOT NULL,             -- as written in the dataset
  attrs             jsonb NOT NULL,            -- {"product_type": "dress", "color": "burgundy", "length": "midi", ...}
  price_inr numeric(10,2) NOT NULL,            -- lowest variant price of the colourway
  rating numeric(3,2),
  sizes text[], sizes_in_stock text[], in_stock boolean,
  variant_ids jsonb,                            -- {"m": "UHJvZHVjdFZhcmlhbnQ6...", ...}
  image_url text,
  codes text[],                                 -- SKUs
  embed_text text NOT NULL,
  lex_tsv tsvector NOT NULL,                    -- setweight(A/B/C), built by the indexer
  embedding vector(768) NOT NULL,
  image_embedding vector(768),                  -- reserved for image search, null in v1
  content_hash text NOT NULL, embed_model text NOT NULL, schema_hash text NOT NULL,
  created_at timestamptz,                       -- dataset created_at, for "newest"
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON search.colourway_doc USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON search.colourway_doc USING gin (lex_tsv);
CREATE INDEX ON search.colourway_doc USING gin (name gin_trgm_ops);
CREATE INDEX ON search.colourway_doc USING gin (codes);
CREATE INDEX ON search.colourway_doc USING gin (attrs jsonb_path_ops);
CREATE INDEX ON search.colourway_doc USING gin (sizes_in_stock);
CREATE INDEX ON search.colourway_doc (price_inr);

CREATE TABLE search.variant_stock (sku text PRIMARY KEY, doc_id text, size text,
  quantity_free numeric, as_of timestamptz);
```

An enum filter with several values (D-19) becomes `attrs->>'color' = ANY(:values)`. A size filter becomes `sizes_in_stock && :sizes`. Number ranges become plain comparisons on the typed columns. The search API builds these from the attribute schema, so a new enum column needs no code change.

The live tables are reached through a view `search.colourway_doc_live`, so a full re-index can swap tables (§7.5). At this size HNSW is optional: exact scans over 6k rows take milliseconds. Keep HNSW with pgvector iterative scan (`hnsw.iterative_scan = relaxed_order`) so filtered queries never return too few rows. When the facet counts show that filters leave fewer than about 2,000 rows, the search API forces an exact scan. This is the PRD's FR-4 fallback. *As built (2026-12-11): the query counts the rows its filters leave (only when there are filters) and scans exactly below 2,000; otherwise HNSW with `hnsw.ef_search` = 40 and `iterative_scan = relaxed_order`, which keeps the planner on the index (`docs/specs/search_index.md` §8).*

### 7.3 Embedding model

**Revised 2026-12-10 (D-23).** Three local models are tested in WP4 on 30–50 reviewed queries, each with and without the description, on .26 (CPU only: i5-8400, 6 cores, no GPU):

| Option | Dim | Context | Licence | Pros | Cons |
|---|---|---|---|---|---|
| `google/embeddinggemma-2` (Sept/Oct 2026) | 768 (Matryoshka: 512/256/128) | 8,192 | Apache 2.0 | Newest; small text backbone (270M), so fast on CPU; the same model can embed product photos later (§5.5) | Task prefixes must be taken from the model card; float32/bfloat16 only |
| `Qwen/Qwen3-Embedding-0.6B` | 1024 (Matryoshka) | 32k | Apache 2.0 | Strongest small text model on MTEB English v2 (70.47) | Slower on CPU; query instruction prefix needed |
| `BAAI/bge-base-en-v1.5` (baseline, old D-12) | 768 | 512 | MIT | Fastest; well known | 2023 model; weaker than the newer two |

Rule (proposal P-1 in `docs/specs/search_index.md`): pick the best hybrid NDCG@10. A slower model must beat a faster one by ≥ 0.02, and query embedding p95 must be ≤ 100 ms on .26. Not tested: models of 8B and more (too slow without a GPU), non-commercial weights (Jina v5, OpenEmbed), and external APIs (Gemini embeddings: network hop, quota, and shopper text leaves our servers). bge-m3 comes back only if Hindi/Hinglish queries matter.

**Result (2026-12-11, `docs/specs/search_index.md` §7.3):** `google/embeddinggemma-2` with the description, hybrid NDCG@10 0.687 (Qwen3-0.6B 0.644, bge-base 0.631, keyword only 0.550), query p95 74 ms, about 4.7 GB RAM. Qwen3 was not eligible (p95 215 ms).

### 7.4 Updates

| Change | Trigger | Action |
|---|---|---|
| Stock | Every 30 min (2026-12-11; was 2 min): read-only SQL on Odoo (the same join as `stock_sync.py`: `stock_quant` → `product_product` → internal locations of **S010**, **restricted to templates under `All / Women` (category 22, child_of)**, because S010 also holds `online`/`social`/`outlet`/`fmcg` stock) | Update `variant_stock`, then recompute `sizes_in_stock` and `in_stock` for the affected documents. No re-embedding. |
| Price or name change | An Odoo edit, carried to Saleor by D-20; seen by the **shop sync** (Saleor public API, nightly, configurable; D-25) | A price updates the payload only (the card price is the Saleor `women` price). A name change rebuilds the document and re-embeds it (`content_hash` changed). |
| New product created in Odoo | D-20 creates it in Saleor (`externalReference` `odoo-tmpl-<id>`); seen by the shop sync | Indexed from Saleor data (name, description, category, `w-*` values; the product type stays empty, `docs/specs/search_index.md` D-18). No `ai_summary`, tags or rating, so it ranks a little lower. Attribute values outside the schema are reported. A new size or colour of a catalogue product joins or copies its catalogue entry. |
| Product removed or unlisted | An Odoo archive (D-20 removes the `women` listing); seen by the shop sync | Delete the document; listed in reports, not a check failure (`docs/specs/search_index.md` D-17). `build` and the shop sync stop without writing if more than 5% would disappear at once. |
| Attributes, images or category of a known product | Not carried to Saleor by D-20 (R-10) | Not updated; a new snapshot and a full build cover them |
| Drift | The shop sync report: Saleor vs `id_map`, and **Odoo vs Saleor prices** (read-only SQL) | Logged, not fixed: price mismatches are the symptom of OQ-10. |

### 7.5 Full re-index

A full build writes `search.colourway_doc_vN`, runs the eval smoke set (§10.4) against it, and then switches the view `search.colourway_doc_live` in one transaction. The previous table is kept for a fast rollback. It runs when the embedding model, the attribute schema (`schema_hash`), the dataset snapshot or the document template changes. Until WP8's smoke set exists, WP4's reviewed test queries are the gate (`docs/specs/search_index.md` P-6).

### 7.6 Inputs for WP4 (state on 2026-12-10; spec `docs/specs/search_index.md`)

| Input | Where | Note |
|---|---|---|
| `catalog.csv` (20,766 rows), `attribute_schema.json` | Repo `data/processed/` on .76 and on .26 (re-generated by Phase 1, identical SHA-256) | Source of document text and filter values |
| `id_map.csv` | Made on .76; **copied to .26 by the user** (D-26) | Saleor product/variant ids and slugs, Odoo ids |
| Saleor | `women` channel, 2,938 products, images on Saleor media, stock in `prism-central-dc`. **Public API works without a token** (checked from .26 on 2026-12-10). | Names, prices, images and products added later (D-25). Image URLs are absolute (`http://172.27.133.76:8000/thumbnail/<id>/<size>/`); the index stores the path only. |
| Odoo | `All / Women` = category 22; stock in S010/Stock; read with prism-sync's `ODOO_RO_DSN` in read-only sessions (D-26, R-16) | Stock query must filter by category, not warehouse (D-21) |
| Index host | **.26:** PostgreSQL 18.6 on 127.0.0.1:5432; **pgvector 0.8.7 installed and `PRISM_Product_Search` created** (2026-12-10); i5-8400, 6 cores, no GPU, 15 GB RAM, 532 GB free. Later **.173** (D-22). | Done on .26 (`docs/specs/search_index.md` §4.1) |
| Known gaps | `price_extra` edits in Odoo do not reach Saleor (OQ-10, out of WP4); storefront product pages are cached up to 1 h (R-15) | The card price is the Saleor price (D-25); mismatches are reported; live stock check on shown cards stays (D-16) |

---

## 8. Retrieval layer and chatbot

### 8.1 Search API

| Endpoint | Purpose |
|---|---|
| `POST /v1/search` | `{query, keywords?, filters, sort?, limit, exclude_product_ids?, channel}` → `{results: [style card], applied_filters, relaxed: [...], timing}` |
| `GET /v1/lookup?code=` | SKU → style card |
| `GET /v1/styles/{product_id}` | All colourways, sizes, stock and attributes for one style ("tell me more about the second one") |
| `GET /v1/facets` | Counts per filter value (optional, for widget chips) |
| `GET /health` | Liveness and index version |

Access is internal only, with a bearer token. The chat service calls it, and later the storefront server and an MCP tool may too.

### 8.2 Hybrid retrieval (one SQL round trip)

```sql
WITH f AS (SELECT * FROM search.colourway_doc_live WHERE <hard filters>),
dense AS (
  SELECT doc_id, row_number() OVER (ORDER BY embedding <=> :qvec) AS r
  FROM f ORDER BY embedding <=> :qvec LIMIT 100),
lex AS (
  SELECT doc_id, row_number() OVER (ORDER BY ts_rank_cd(lex_tsv, :tsq) DESC) AS r
  FROM f WHERE lex_tsv @@ :tsq ORDER BY ts_rank_cd(lex_tsv, :tsq) DESC LIMIT 100),
fused AS (
  SELECT doc_id, sum(1.0 / (60 + r)) AS rrf
  FROM (SELECT * FROM dense UNION ALL SELECT * FROM lex) u GROUP BY doc_id)
SELECT d.*, fused.rrf FROM fused JOIN f d USING (doc_id) ORDER BY rrf DESC LIMIT 100;
```

**As built in WP4 (2026-12-11, `src/retrieval/hybrid_sql.py`).** The same lists and fusion, with one change of shape: each list reads the version table **directly** with the hard filters, instead of a shared `f` CTE. A materialised `f` stops the GIN and HNSW indexes from being used. That first version took 151 ms p95; now it takes **18 ms p50 and 34 ms p95** on the 40 test queries. Each list keeps at most 2 colourways per product; the `pg_trgm` name list runs only when full text has fewer than 10 hits.

- The **hard filters** are pushed inside both lists (PRD FR-4). `in_stock` is a hard filter by default. "Size M" becomes `sizes_in_stock && ARRAY['m']`.
- `:tsq` is built from the semantic query plus keywords with `websearch_to_tsquery('english', …)`, after synonym expansion (§8.4). A `pg_trgm` similarity on `name` catches typos ("openwork cover up", "moissanit ring") as a third list when the full-text list is short.
- **RRF** uses k = 60 (PRD).
- **Rerank (optional, behind a flag).** `bge-reranker-base` in ONNX on the top 50 takes about 80–150 ms on CPU. It is kept only if it gains ≥ 0.03 NDCG@10 on the eval.
- **Business rules.** Hide out-of-stock items unless the shopper asks. Allow at most 2 colourways per style before collapsing. Cap repetition of one product type in "broad" queries. Reserve 10% of slots for new items once there is traffic (PRD FR-5, Phase 3).
- **Collapse to style.** The best colourway per style wins. The card shows the matched colour plus "also in N colours".

### 8.3 Exact-code fast path

A regex detects the dataset's SKU pattern (`^\d{15}$`; every SKU is 15 digits). The lookup on `codes` returns a single card. This meets the PRD's ≥ 99% exact-match target without relying on embeddings.

### 8.4 Query understanding (D-14)

The chat LLM receives one tool, with a strict schema. The **filter part is generated from `attribute_schema.json`** at service start-up: each `enum` column becomes an array of its listed values (D-19: several values = OR), and each `number_range` column becomes a `{"$gte", "$lte", …}` object with the schema's operators. Free-text (`string`) columns are not filters; their words go into `semantic_query` and `keywords`.

```json
{
  "name": "search_products",
  "input_schema": {
    "type": "object", "additionalProperties": false,
    "required": ["semantic_query", "mode"],
    "properties": {
      "semantic_query": {"type": "string", "description": "What the shopper wants, without the hard constraints"},
      "keywords":       {"type": "array", "items": {"type": "string"}},
      "mode":           {"enum": ["new", "refine"], "description": "refine = keep earlier filters"},
      "filters": {
        "type": "object", "additionalProperties": false,
        "properties": {
          "product_type": {"type": "array", "items": {"enum": ["dress", "midi dress", "ring", "...270 values from the schema..."]}},
          "color":        {"type": "array", "items": {"enum": ["black", "burgundy", "scarlet", "...716 values..."]}},
          "size":         {"type": "array", "items": {"enum": ["s", "m", "2xl", "xxl", "one size", "...82 values..."]}},
          "length":       {"type": "array", "items": {"enum": ["midi", "maxi", "mini", "...24 values..."]}},
          "material":     {"type": "array", "items": {"enum": ["cotton", "cotton, polyester", "...311 values..."]}},
          "...":          "one array per enum column: category, fit, style, pattern, silhouette, season, closure",
          "price_inr":    {"type": "object", "properties": {"$gte": {"type": "number"}, "$lte": {"type": "number"}}},
          "rating":       {"type": "object", "properties": {"$gte": {"type": "number"}}}
        }
      },
      "include_out_of_stock": {"type": "boolean"},
      "sort":           {"enum": ["relevance", "price_asc", "price_desc", "newest", "rating"]},
      "exclude_product_ids": {"type": "array", "items": {"type": "string"}}
    }
  }
}
```

The tool description carries the old POC's extraction rules (§5.3): only stated values, lower case, values only for their own attribute, fixed number-range operators, and D-19 (select every listed value that names what the shopper said). A second tool, `get_style(product_id)`, answers questions about one product.

**Server-side validation** before any search:
- Every enum value is checked against `attribute_schema.json`, and unknown values are dropped (defence in depth).
- A size that no product of the requested type has triggers a clarification.
- Price ranges are clamped, and "under 5k" is handled.
- In `refine` mode the new filters are merged into `active_filters`; in `new` mode they replace them.

**Synonym map** (config, also applied to the lexical query). It covers Indian English words for a catalogue written in US English. Examples: one-piece → dress; trousers → pants; top-wear → tops; bottoms → pants/skirts/shorts; jeggings → leggings; party wear → party, cocktail; kurti/saree/lehenga → *not carried* (say so honestly, then offer the nearest items, such as tunic tops or maxi dresses).

**Follow-ups.** The session holds `active_filters`, `last_results` (ordered style keys) and the last 8 turns. Examples:
- "Show me in blue": refine, color = every listed blue value ("blue", "light blue", "dark blue", "navy", …).
- "Cheaper": refine, `price_inr.$lte` = 0.9 × the lowest price shown.
- "The second one in size L?": `get_style(last_results[1])`, then check the size.
- "Something different": `exclude_product_ids = last_results`.

The state is shown to the model as a short system block on each turn.

**Zero results.** A relaxation ladder runs inside the search API, one step at a time: drop `style`/`silhouette`/`closure` → drop `material`/`pattern` → widen price by 20% → drop `color` (the colour words stay in the semantic query) → drop `size` (and say the item is not in that size). The API returns `relaxed: [...]`, and the bot tells the shopper what it changed. It never pretends an exact match exists.

### 8.5 Grounded answer generation (D-15)

- **Cards come from data.** Name, image, colour, price, rating and sizes in stock come from the index row. Card stock badges come from the live Saleor check (`productVariants(ids:…, channel:"women") { quantityAvailable }`), which runs in parallel with LLM call 2.
- **The reply is structured.** `{reply_text, featured_ids, follow_up_chips}`. Any `featured_ids` not in the current results is dropped, and if that empties the list, the turn falls back to a neutral template.
- **The reply text** may describe fit, occasion and style only from the attributes and summary in the cards. It must not state prices, stock counts or delivery promises; the cards show those. A guard (extending `claims.py`) detects ₹ amounts or "in stock / only N left" in the text. It gets one correction round, then strips the sentence.
- **Leak guard.** The existing `leaks.py` strips SKUs and Saleor ids from the text.
- **Honest misses.** If nothing matches, the bot says so and offers the relaxed results.

### 8.6 Chat service

| Aspect | Design | Reused from |
|---|---|---|
| Runtime | FastAPI, `POST /v1/chat/turn` streaming SSE events `products`, `reply_delta`, `done` | — |
| Agent loop | LangGraph model → tools → model, at most 3 steps, final step with `tool_choice="none"` | `prism_voice_backend/app/agent.py` (`build_graph`) |
| Session | Redis `chat:session:{id}`, TTL 1800 s, last 8 turns, a lock per session, plus `active_filters` and `last_results` | `app/session.py` |
| Tracing | Langfuse traces and spans with PII masking; search latency, filters and result ids logged | `app/tracing.py` |
| Guards | Claims (extended for price and stock), leaks, unknown tools | `app/claims.py`, `app/leaks.py` |
| Model | Gateway `LLM_MODEL` (Haiku-class) for both calls, temperature 0. Try Sonnet 5.5 for call 2 if eval reply quality is short of target. Prompt caching on the system prompt and tool schema. | `app/agent.py` `chat_model()` |
| Tools | `search_products`, `get_style`, run in-process as HTTP calls to the search API. No MCP hop in v1: the voice backend opens an MCP session and lists tools on every turn, which adds latency. | — |
| Safety | Message length cap, rate limit per session and IP (Redis), injection hygiene in the prompt; tool arguments are validated server-side | `app/prompt.py` rules |
| Phase 3 | MCP tool `search_catalog` in `retail_shared_mcp` (the name `search_products` is already taken there) for the voice agent | `server.py`, `config.py` |

### 8.7 Storefront

- **Separate deployment of the Paper storefront** for the women's store — **live since 2026-12-08** at `http://172.27.133.76:8302/` (redirects to `/en/women`; `/opt/prism-storefront`, branch `feat/women-storefront` commit `f2f98f3d`, systemd `prism-storefront-women`, `.env.women`). A per-channel navbar shows the "Women" menu (6 categories) only on 8302; 8301 shows FMCG; 8300 (`online`) hides Women. Product pages are cached for up to 1 hour unless Saleor webhooks revalidate them.
- **Chat widget.** Mount it in `src/app/(storefront)/[locale]/[channel]/(main)/layout.tsx`, next to the cart drawer slot. It reads `locale` and `channel` from params.
- **Proxy route** `src/app/api/chat/route.ts`. It forwards to the chat service with a server-side token, keeps the session id in a cookie, and streams SSE.
- **Cards** link to `/{locale}/women/products/{slug}?variant={variant_id}`, so the product page opens on the matched colour and size.
- **Phase 2:** switch the storefront search page to the hybrid search API by replacing the implementation in `src/lib/search/saleor-provider.ts` (the module is designed for this).

---

## 9. Latency and cost budgets

| Stage | Budget (p95) |
|---|---|
| Query embedding (CPU; EmbeddingGemma 2, chosen in WP4: p95 74 ms on .26, cap 100 ms, D-23) | ~75 ms |
| Hybrid SQL (filters + dense + full text + RRF) | 60 ms (measured in WP4, 2026-12-11: 34 ms p95 on the 40 test queries, `docs/specs/search_index.md` §8) |
| Rerank top 50 (if on) | 150 ms |
| **Search API total** | **< 150 ms without rerank; < 300 ms with it** |
| LLM call 1 (tool call, cached prompt) | 1.2 s |
| Cards visible to the shopper | **< 1.8 s** after send |
| LLM call 2 first token | 0.8 s after cards |
| **Full turn** | **< 5 s** |

The voice backend measures 8.7 s p95 for single-tool turns. The differences here are streaming, cards shown before the reply, prompt caching, a reused HTTP client, no per-turn MCP tool listing, and the stock check running in parallel.

**Cost per turn:** 2 calls of about 12–16k input tokens each and about 300 output tokens in total. Most of the input is the system prompt and the generated tool schema with its enum value lists (§5.2), which are static and cacheable. On Haiku 4.5 that is about $0.03 per turn uncached and about $0.006 with caching. On Haiku 5.5 it is under $0.003. Infrastructure: one Postgres container (2 vCPU, 4 GB covers 6k documents with lots of room), plus two small Python services.

---

## 10. Evaluation

### 10.1 Golden query set (WP8)

| Slice | Count | Example |
|---|---|---|
| Exact code | 30 | "100100477831242" |
| Product name | 30 | "openwork knit cover up", "ruffle hem high low midi" (with typos) |
| Type + attributes | 50 | "black velvet midi dress", "high-waisted wide leg pants", "moissanite ring" |
| Colour and size wording (D-19) | 30 | "red dress" (must include scarlet and burgundy), "XXL top" (must include 2XL), "one size cover-up" |
| Intent / occasion | 40 | "something for a beach vacation", "date night outfit", "office wear that isn't boring" |
| Indian vocabulary | 20 | "one piece for a party", "western top for college" |
| Constraints | 30 | "midi dress under ₹4,000 in size M", "rated 4.8 or more" |
| No match | 15 | "men's shirt", "saree", "kids frock" |
| Multi-turn scripts | 15 (3–5 turns each) | "maxi dress" → "in blue" → "cheaper" → "the second one in L?" |

**Labels.** Results are pooled from the top 20 of lexical-only, dense-only and hybrid. A stronger model (Sonnet 5.5 or Opus 5.5) grades relevance 0–3 against a written rubric, and a human checks 20% of the grades and every disagreement. The labels are frozen as `golden_v1`.

### 10.2 Metrics and targets

| Stage | Metric | MVP target | Production target |
|---|---|---|---|
| Retrieval | Recall@50 | ≥ 0.85 | ≥ 0.92 |
| Ranking | NDCG@10 | ≥ 0.70 | ≥ 0.78 |
| Exact code | Top-1 hit rate | ≥ 0.99 | ≥ 0.99 |
| Coverage | Zero-result rate (excluding true no-match queries) | < 3% | < 2% |
| No-match honesty | Correct "we don't carry this" | ≥ 0.90 | ≥ 0.95 |
| Query understanding | Filter-extraction exact match per query / per field | ≥ 0.85 / ≥ 0.95 | ≥ 0.90 / ≥ 0.97 |
| Value mapping (D-19) | Recall of the expected enum values per filter (for example every red shade for "red") | ≥ 0.85 | ≥ 0.92 |
| Follow-ups | Correct state carried across a script | ≥ 0.85 | ≥ 0.90 |
| Grounding | Invented products / wrong price or stock statements | **0 / 0** | **0 / 0** |
| Latency | Search API p95; full turn p95 | < 300 ms; < 6 s | < 200 ms; < 5 s |
| Online (Phase 3) | Card CTR, add-to-cart from chat, thumbs up, conversion | baseline | statistically significant lift in A/B |

### 10.3 Ablations (they prove what each part is worth)

The same golden set runs against lexical-only, dense-only, hybrid, hybrid + rerank, **hybrid without attribute filters** (what the generated schema adds) and **D-19 off** (literal values only, as in the old POC). Results go into a dated report in `evals/reports/`, using the format of `prism_voice_backend/evals`.

### 10.4 Gates

- A 40-query **smoke set** runs on every full re-index before the view swap (§7.5).
- The **full eval** runs on any change to the prompt, model, attribute schema, dataset snapshot or ranking. A drop of more than 0.02 NDCG@10 blocks the change.

---

## 11. Fit with the existing PRISM setup

| Concern | Today | With this design |
|---|---|---|
| Product ownership | Odoo owns products and pushes them to Saleor through prism-sync. | The loader wrote the women catalogue to both Odoo and Saleor once (done). Odoo is now the system of record; its changes reach the `women` channel through D-20. |
| prism-sync | Product, stock, customer and order flows | **As built:** a women branch in `product_sync.py` + `women_products.py` handler (D-20, superseding the D-17 exclusion); `women` → Odoo team 1 / pricelist 1 in `deploy/order-worker.json` (not in git; tested with Saleor #352056 → Odoo S351981). Stock and customers work as today. |
| Saleor | `online`, `social`, `fmcg` channels; apparel types with `colour`/`size` | New `women` channel, warehouse, shipping zone, category tree, product types and `w-*` attributes. The other channels are untouched. |
| Storefront | Deployments on 8300 (`online`) and 8301 (`fmcg`) | A third deployment for `women` on 8302 (live); the chat widget is still to build (WP7). |
| MCP server | Tools for voice, enrichment, promo | No change in v1. `search_catalog` tool in Phase 3. |
| Databases | Odoo, Saleor, prism_sync | New `PRISM_Product_Search` database in an existing PostgreSQL on the index host (.26, later .173; own role; D-22). Read-only access to Odoo for stock with prism-sync's read-only DSN (D-26). |
| LLM | LiteLLM gateway | Same gateway, for chat only (no batch enrichment). |
| Observability | Langfuse, the DLQ Streamlit app, log files | Langfuse for chat; a `search.query_log` table (query, filters, result ids, latency, zero-result flag); WP1 run logs in `logs/catalog/`. |
| Security | JWT for MCP, JWS for Saleor webhooks, shared tokens | Internal token for the search API; the chat endpoint is public only through the storefront proxy, with rate limits; the Saleor app token is stored only on the server. |

---

## 12. Risks and open questions

### 12.1 Risks

| ID | Risk | Impact | Mitigation |
|---|---|---|---|
| R-01 | The dataset's descriptions, summaries and attributes are AI-written marketing copy, and are not checked by us | A reply can repeat a wrong claim (for example a material) | Replies use only card data (D-15). Spot-check 50 products in WP1. Show the dataset text as is, with no extra claims. |
| R-02 | Source images live on the Livostyle Shopify CDN and can disappear when products are unpublished | Broken images in the shop | **Closed:** the loader uploaded all 14,102 images to Saleor (§6.0). Saleor serves its own copies. |
| R-03 | `product_sync` adopts the directly-loaded variants | Women products show up in `online`/`social`; descriptions are overwritten | **Closed:** D-17 was live before the Odoo load; `verify` found 0 women SKUs in the product outbox; now replaced by D-20 |
| R-04 | Odoo creates Colour × Size combinations that don't exist | Phantom variants, wrong stock | **Closed:** the loader removed 457 combinations; Odoo has exactly 20,766 active women variants (`verify`) |
| R-05 | Vocabulary mismatch (US catalogue, Indian shoppers) | Missed queries | Synonym map, Indian-vocabulary eval slice, query logs reviewed weekly |
| R-06 | Free-text attribute values (716 colours, 82 sizes, compound materials) and no fixed vocabulary | Filters miss products ("red" vs "scarlet", "XXL" vs "2XL") or the LLM picks wrong values | D-19 multi-value selection; server-side check against the schema; the value-mapping eval slice and metric (§10); the relaxation ladder drops a filter that returns nothing |
| R-07 | Stock in the index is up to about 32 min stale (2 min Odoo cron + 30 min refresh, 2026-12-11) | A card says available, the product page says sold out | Live Saleor check for the cards shown (D-16) |
| R-08 | The pinned snapshot ages; the live upstream catalogue keeps changing | Demo products differ from the live Livostyle site | Accepted for the POC (D-10). Re-pull on purpose and re-run WP1, WP3 and WP4. |
| R-09 | USD→INR prices look unrealistic | Odd price filters | Configurable FX and rounding; FX 88 accepted for the demo (OQ-02) |
| R-10 | Odoo changes after go-live don't fully reach Saleor or the index | Drift between Odoo, Saleor and the index | **Mostly mitigated by D-20** (name, price, archive, new products). Remaining: `price_extra` edits don't trigger the sync (OQ-10); images, attributes and category of known products are not updated. **Index side settled (D-25):** the shop sync follows Saleor for new, renamed and removed products and prices, and reports Odoo/Saleor price mismatches (§7.4) |
| R-11 | Bulk XML-RPC hits Odoo worker time limits | Partial loads | **Closed:** the full load completed with chunking and idempotent re-runs (`limit_time_real` = 600) |
| R-12 | The gateway has no Haiku 5.5, Sonnet 5.5 or embeddings | Higher cost or a model change | Cost is small either way (§9); local embeddings (D-12) |
| R-13 | Third-party content: the product names, copy and photos are a real US retailer's catalogue. The MIT licence covers the repository; the photos may also involve supplier rights. | Using it in a public or client-facing shop may need permission | Use it for internal and client demos only, and do not present it as the client's own catalogue. Accepted for the demo (OQ-01); confirm again before any public use. |
| R-14 | Large enum lists in the tool schema (about 2,100 values) | Higher token use; the model may pick near-miss values | Prompt caching; server-side validation; OQ-08 |
| R-15 | Storefront product pages are cached for up to 1 hour | A page can show an old price or availability after an Odoo change | Saleor webhooks to revalidate pages; live stock check in chat cards (D-16). Out of WP4's scope. |
| R-16 | prism-sync's `ODOO_RO_DSN` is copied to .26 and later .173 (D-26). **Its login `odoo_rw` has write rights** (INSERT/UPDATE on Odoo tables; checked 2026-12-10). | A leaked copy can change Odoo data; a bug could write to Odoo; rotating the password breaks prism-sync and the index together | Stored only in `.env` (mode 600, never printed or committed); the indexer opens every Odoo session with `default_transaction_read_only=on`, so PostgreSQL rejects writes; a dedicated SELECT-only role before the move to .173 is recommended |
| R-17 | The embedding model runs on a CPU-only machine (.26: i5-8400) | A stronger model can be too slow per query | The WP4 model test measures query p95 on .26 and caps it at 100 ms (D-23) |

### 12.2 Open questions

| ID | Question | Owner | Needed by |
|---|---|---|---|
| OQ-01 | Is the open Livostyle dataset acceptable for the client demo, and will the client's own catalogue replace it later? If it will, the Magento preprocessing and enrichment design (v1.0 of this document) comes back. **Answered 2026-12-08: accepted for the demo.** Replacement later is still open. | Client / PM | Phase 1 |
| OQ-02 | Which USD→INR rate and rounding rule should we use? (Placeholder: FX 88, `ceil(usd × FX / 100) × 100 − 1`.) **Answered: FX 88 with that rounding.** | Client / PM | WP1 |
| OQ-03 | Which Odoo warehouse and Saleor shipping zone serve the women channel? **Answered: S010 / `prism-central-dc`, zone India (D-21).** | Ops | WP3 |
| OQ-04 | Which models does the LiteLLM gateway offer (Haiku 4.5/5.5, Sonnet 5.5, embeddings), with what rate limits? | Platform | WP6 |
| OQ-05 | Server resources for the new containers (CPU, RAM, disk, Docker access)? **Answered 2026-12-10 (D-22):** no new container; `PRISM_Product_Search` is a new database in the existing PostgreSQL on .26 (development: PostgreSQL 18, 6 cores, 15 GB RAM, no GPU), later .173. | Platform | WP4 |
| OQ-06 | How was the `SKU-AP…` apparel catalogue loaded, and why doesn't `product_sync` disturb it? | Team | WP0 |
| OQ-07 | Where is the women storefront hosted, and on what domain? **Hosted on .76:8302**; a public domain is still open. The index stores image paths with the host in a setting, so a domain change needs no re-index. | Team | WP7 |
| OQ-08 | Is the schema threshold of 800 right, or should some columns (for example `material` or `silhouette`) stay free text to keep the tool schema small? Is D-19 (multi-value OR) accepted? | Team | WP5 |
| OQ-09 | WP4: where does the indexer read product data from — `catalog.csv` + `id_map.csv` only, or also Odoo/Saleor so that products created or changed in Odoo after the load (D-20) are indexed? Which price is authoritative while `price_extra` edits don't sync? **Answered 2026-12-10 (D-25):** `catalog.csv` + `id_map.csv` (copied from .76), plus a shop sync from the Saleor `women` channel for new, renamed and removed products; the card price is the Saleor price. | Team | WP4 |
| OQ-10 | Should prism-sync also sync per-size/colour `price_extra` edits (today only product/template edits trigger it)? **2026-12-10:** kept out of WP4 and still open; WP4 reports Odoo/Saleor price mismatches. | Team | Phase 2 |

---

## 13. Phased rollout

| Phase | Scope | Exit criteria |
|---|---|---|
| **0. Groundwork** (2–3 days) | WP0 server checks; first draft of the golden set; answers to OQ-01, OQ-02 and OQ-04 | Checklist in Appendix F done |
| **1. MVP / demo** (about 2–3 weeks) | WP1 dataset load (`docs/specs/ingestion.md`); WP3 loader (Saleor with images, Odoo, stock, D-17); WP4 index (full build + stock refresh); WP5 search API (no rerank); WP6 chat v1; WP7 widget in the women storefront; WP8 baseline eval | MVP targets in §10.2; a demo script of 10 conversations passes; zero grounding errors |
| **2. Hardening** (2–3 weeks) | Reranker spike, ParadeDB spike (if lexical lags), synonym tuning from logs, relaxation ladder tuning, D-19 tuning from the value-mapping metric, Langfuse dashboards, hybrid search on the storefront search page | Production retrieval targets met offline; p95 latency targets met under a 20 RPS load test |
| **3. Production** | Move the index to .173 and schedule its jobs (D-22); updates for images and attributes of known products (new, renamed and removed products and prices are already covered by D-20 + the WP4 shop sync, D-25); monitoring and alerts; A/B test (10% traffic); `search_catalog` MCP tool for voice; image embeddings as a third RRF list (§5.5); new-item exposure slots; click-log learning (fine-tune after 50k pairs) | Online lift is statistically significant; drift checks stay clean for 2 weeks |

**Status 2026-12-08:** Phase 0 checks done for WP3 (`docs/runs/phase_2/phase_2_server_checks.md`; LiteLLM items open). Phase 1: WP1 ✅, WP3 ✅, women order routing ✅, women product sync ✅ (D-20), WP7 storefront deployed (widget pending). **Next: WP4** — decisions taken 2026-12-10 (D-22 to D-26), spec drafted in `docs/specs/search_index.md`, runs on .26.

**Status 2026-12-11:** WP4 built and verified on .26: index version 2 live, all checks pass (`docs/specs/search_index.md` §9.1). On the 40 seed queries it scores Recall@50 0.810 and NDCG@10 0.687, below the MVP targets of §10.2 / PRD §6; query understanding (WP6), the optional reranker and WP8's golden set come next. Next in the plan: WP5 search API.

**How success is measured:** the offline targets in §10.2 gate each phase. In production, the primary metric is **add-to-cart rate from chat sessions**, with guardrails on zero grounding errors, zero-result rate and p95 latency.

---

## 14. Work packages (one handoff prompt each)

Each work package is self-contained. A handoff prompt should include the WP text, the referenced sections and Appendix F. Shared rules for every WP: work on a feature branch; never push; ask before touching live systems (the Saleor schema, shared databases, Odoo restarts, daemons); write tests for pure functions; record run reports in `reports/`.

| WP | Goal | Inputs | Outputs | Reuse | Acceptance |
|---|---|---|---|---|---|
| **WP0** Server checks | Confirm the assumptions in Appendix F. **Done for WP3** (`docs/runs/phase_2/phase_2_server_checks.md`); items 9–12 remain for WP4–WP7 | Server access | A filled-in checklist + notes | — | Every item answered; blockers raised |
| **WP1** Dataset load | **Done.** Pinned JSON → catalogue file + attribute schema (§4, §5, `docs/specs/ingestion.md`) | `data/raw/livostyle/products.json` (commit `0ce98ce`), FX config | `data/processed/catalog.csv`, `attribute_schema.json`, run log | `csv_schema_generator.py` logic, `src/common/` | 20,766 rows from 2,938 products; unique SKUs; schema matches §5.2; repeatable output |
| ~~WP2~~ | **Removed** (no AI enrichment, D-04) | — | — | — | — |
| **WP3** Loader | **Done** (`docs/specs/shop_load.md`, `src/shop_load/`, verify 20/20). Saleor + Odoo + stock (§6) | `catalog.csv`, Saleor app token, Odoo integration user | Saleor setup, products and images, Odoo templates and variants, stock, `id_map`, the D-17 patch | `saleor_image_upload.py` (GraphQL batching, image upload), `odoo_xmlrpc.py` pattern | Odoo variant count = Saleor variant count = 20,766; every product has its images; variant prices match; stock sample matches (§6.5); `online`/`social` untouched |
| **WP4** Index | **Built on .26, 2026-12-11** (`docs/specs/search_index.md`; version 2 live, all §9 checks pass). `PRISM_Product_Search` DB + indexer (§7, inputs in §7.6, D-22 to D-26) | `catalog.csv`, `attribute_schema.json`, `id_map.csv` (copied from .76), Saleor public API, prism-sync's Odoo read-only DSN | Schema, model test (3 local models), a full build with versions and view swap, a stock refresh (30 min), a nightly shop sync, a `query` tool, test queries (WP8 seed) | Phase 1/2 patterns (`src/common/`, report format) | 6,186 catalogue documents; model chosen by the test; stock refresh < 10 s; re-run re-embeds 0; spot and query checks pass (`docs/specs/search_index.md` §9) |
| **WP5** Search API | Hybrid retrieval (§8.1–8.4) | Index, `attribute_schema.json` | FastAPI service with search, lookup, style and facets endpoints; filters built from the schema | — | p95 < 150 ms (no rerank) on 1k sampled queries; golden set baseline recorded |
| **WP6** Chat service | Conversation + grounding (§8.4–8.6) | Search API, `attribute_schema.json`, gateway, Redis | FastAPI SSE service; tool schema generated from the attribute schema | `prism_voice_backend` agent, session, tracing, claims, leaks; old POC extraction rules | Multi-turn scripts pass; zero grounding errors on the eval; p95 turn < 6 s |
| **WP7** Storefront | Women channel deployment + widget (§8.7) | Storefront repo, chat service URL | Widget, proxy route, deployment config | Paper storefront channel config | Demo script passes end to end in the browser |
| **WP8** Eval harness | Golden set + metrics (§10) | All of the above | `golden_v1`, `run_eval.py`, reports, smoke set | `prism_voice_backend/evals` | Report shows every §10.2 metric and the ablations |

---

## Appendix A. Data audit commands

The figures in §4.1 come from Python profiling of `data/products.json` at commit `0ce98ce` (standard `json` module). Key definitions:
- Colourway = product id + colour, lower-cased.
- Distinct values = after `strip().lower()`, the same rule the schema generator uses.
- Category level 2 = the second element of `category.full_path` split on " > ".

WP1's checks re-measure these counts on every run (`docs/specs/ingestion.md` §6).

## Appendix B. Attribute schema

There is no hand-written taxonomy. The source of truth is `data/processed/attribute_schema.json`, generated by WP1 (§5.2). Its shape follows the old POC's generator:

```json
{
  "color":     {"type": "enum", "rules": {"values": ["beige", "black", "burgundy", "..."]}},
  "price_inr": {"type": "number_range", "rules": {"operators": ["$eq", "$lt", "$gt", "$gte", "$lte"]}},
  "best_for":  {"type": "string", "rules": {"description": "free text attribute"}}
}
```

## Appendix C. Sample search document (JSON view)

```json
{
  "doc_id": "7820194119819--burgundy",
  "product_id": "7820194119819",
  "name": "Ruffle Hem High-Low Midi Dress with 3/4 Sleeves – Plus Size",
  "colour_name": "Burgundy",
  "attrs": {
    "product_type": "dress", "category": "dresses", "color": "burgundy",
    "material": "polyester, spandex, velvet", "fit": "regular", "style": "cocktail, elegant",
    "pattern": "abstract", "length": "midi", "silhouette": "a-line", "season": "all-season", "closure": "pullover"
  },
  "price_inr": 5899.00, "rating": 5.0,
  "sizes": ["1xl", "2xl", "3xl"], "sizes_in_stock": ["1xl", "3xl"], "in_stock": true,
  "codes": ["...15-digit SKUs of the Burgundy variants..."],
  "embed_text": "Ruffle Hem High-Low Midi Dress with 3/4 Sleeves – Plus Size. Dress. Colour: Burgundy. A plus size midi dress with a boat neck, 3/4 sleeves, ruffle hem and high-low hemline... Length: midi. Silhouette: A-line. Material: polyester, spandex, velvet. Style: cocktail, elegant. Best for: everyday, date night, events."
}
```

## Appendix D. Card payload (search API → chat → widget)

```json
{
  "product_id": "7820194119819", "name": "Ruffle Hem High-Low Midi Dress with 3/4 Sleeves – Plus Size",
  "matched_colour": "Burgundy", "colour_count": 4,
  "price_inr": 5899.00, "rating": 5.0,
  "sizes_in_stock": ["1XL", "3XL"],
  "url": "/en/women/products/plus-size-ruffle-hem-high-low-dress?variant=UHJvZHVjdFZhcmlhbnQ6MTIz",
  "image": "https://<saleor-media>/products/plus-size-ruffle-hem-high-low-dress-1.webp", "badges": []
}
```

## Appendix E. Enrichment output schema

Removed in v2.0 (no AI enrichment, D-04).

## Appendix F. Verify on the server (WP0 checklist)

> **Status 2026-12-08:** items 1 (disk), 2, 3, 4, 5, 6, 7 and 13 were answered for WP3 in `docs/runs/phase_2/phase_2_server_checks.md`; item 8 was done afterwards (women order mapping); item 11 is partly answered (storefront on .76:8302). Items 1 (CPU/RAM for new containers), 9, 10 and 12 are still open for WP4–WP6. **2026-12-10:** WP4 runs on .26, not .76, so items 1 and 10 move to `docs/specs/search_index.md` §10 (checks 1–3).

| # | Check | Why |
|---|---|---|
| 1 | Docker available; free CPU, RAM and disk for a Postgres + pgvector database (superseded for WP4 by D-22: an existing PostgreSQL on .26/.173) and two Python services; disk for about 14.1k product images in Saleor media | D-07, OQ-05, §6.2 |
| 2 | Live `prism_saleor_connector/models/product_sync.py` matches `develop` (domain at L40-45, channels at L68-70) | D-17 |
| 3 | How the `SKU-AP…` catalogue was loaded (loader script on the server?) and whether those SKUs exist in Odoo | OQ-06, R-03 |
| 4 | Odoo: variants enabled (`group_product_variant`), `price_extra` on attribute values, `workers` and `limit_time_real`, an integration user with product, stock and warehouse rights | §6.3, R-11 |
| 5 | Odoo warehouse for women stock exists or can be created; its code | §6.5, OQ-03 |
| 6 | Saleor: app token with the permissions in §6.2; `productBulkCreate` input limits on 3.23; `productMediaCreate` upload size limit; existing warehouses and shipping zones | §6.2 |
| 7 | prism-sync stock worker running; warehouse linking via `externalReference` (`scripts/try_ingress.py link-warehouses`) | §6.5 |
| 8 | `deploy/order-worker` channel map: add the `women` channel → Odoo sales team and pricelist, so women orders reach Odoo correctly | §11 |
| 9 | LiteLLM gateway: model list, embeddings endpoint, prompt caching, rate limits, real token prices | OQ-04, §9 |
| 10 | Read-only Odoo DSN reachable from where the indexer runs | D-16 |
| 11 | Storefront hosting: where the women deployment runs; Saleor API URL and CORS for the new domain | OQ-07 |
| 12 | Redis available for chat sessions (separate DB index from voice) | §8.6 |
| 13 | Outbound HTTPS from the loader host to `cdn.shopify.com` (image download) | §6.2 |
