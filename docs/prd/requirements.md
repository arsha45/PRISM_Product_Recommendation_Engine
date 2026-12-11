# PRD: Hybrid Semantic Product Search and Chatbot (women's fashion catalogue)

| Item | Value |
|---|---|
| Version | **2.0** (2026-12-10; facts updated 2026-12-11 to the as-built WP4 state). Replaces PRD v1.0, the PDF `docs/prd/archive/prd_v1.pdf` (2026-12-02, written for a 67,000-product client CSV), which is kept as history. §8 lists what changed. |
| Status | Draft for review. Phase 1, Phase 2 and WP4 are built (§7). |
| Catalogue | Livostyle open women's fashion dataset (MIT), pinned commit `0ce98ce`: **2,938 products, 6,186 product + colour combinations, 20,766 SKUs**, loaded into Odoo and the Saleor `women` channel (done 2026-12-08) |
| Primary architecture | Hybrid retrieval: dense vectors + full-text keyword search, fused with RRF, hard filters inside both lists |
| Stack | Python, FastAPI, **PostgreSQL + pgvector** (new database `PRISM_Product_Search` in an existing PostgreSQL), local embedding model on CPU |
| Latency | Search API p95 < 150 ms without reranker (production < 200 ms with it); chat turn p95 < 5 s |
| Design detail | `docs/prd/architecture.md`: the architecture and design document (version 2.3, formerly `hybrid_search_architecture.md`). Index spec: `docs/specs/search_index.md` |

---

## 1. Problem

Shoppers describe what they want in everyday words: *"a flowy maxi dress for a beach trip under ₹5,000 in size M"*.

- **Keyword-only search fails on meaning.** "Something flowy for the beach" shares few words with "boho chiffon maxi dress". Indian English words ("one piece", "western top") rarely appear in a US-written catalogue.
- **Meaning-only (vector) search fails on hard rules.** It can't reliably do "under ₹5,000", "size M" or "in stock". It also blurs exact product names and SKU numbers.
- **A chatbot that answers from memory invents products and prices.**

So the product combines both kinds of search, turns hard constraints into filters, and lets the chatbot show **only real products, with prices and stock from data**.

## 2. Scale and capacity

| Resource | Calculation | Footprint | Decision |
|---|---|---|---|
| Search entries | One per product + colour | **6,186** | "Black dress" finds the black version of a product that also comes in white. One card per product is shown. |
| Vectors (float32) | 6,186 × 768–1,024 × 4 bytes | **19–25 MB** | Full precision, no quantisation, no sharding |
| Index + metadata | ~3× vectors with HNSW, full-text and payload | < 100 MB | Fits easily in one existing PostgreSQL |
| Embedding all entries | ~320 tokens each (max ~460), CPU only | Minutes to tens of minutes, once | Re-embed only entries whose text changed (content hash) |
| Text per entry | All descriptive fields, including the description | ~320 tokens median | Fits every candidate model's input limit; nothing is cut off |

## 3. Functional requirements

### FR-1: Catalogue preparation and search entries
- **No cleaning step.** The dataset is already clean (plain-text descriptions, about 99% filled attributes, unique ids). It is flattened to one row per SKU with INR prices (`docs/specs/ingestion.md`).
- **Search entry template:** every descriptive field goes into the embedded text: title, product type, category, colour, AI summary, description, material, fit, style, pattern, length, silhouette, season, closure, best for, care, tags. There is no brand field: the dataset has one supplier for everything.
- **Change detection:** a SHA-256 hash of the embedded text. An entry is re-embedded only when its hash changes.

### FR-2: One store, three structures
In one PostgreSQL database:
- **Dense vector index** (pgvector HNSW, exact scan when filters leave few rows): finds meaning and intent.
- **Keyword index** (PostgreSQL full-text, weighted A/B/C, plus `pg_trgm` for typos): exact product names and words. True BM25 (ParadeDB) is an option if keyword results lag.
- **Mutable metadata** outside the vector: price, sizes, sizes in stock, in stock, rating, created date. These update in milliseconds without re-embedding.

### FR-3: Filters and query understanding
- **Filter values come from the data.** An attribute schema generated from the catalogue lists every allowed value: 716 colours, 82 sizes, 270 product types… A filter may hold **several values combined with OR**, because the values are free text: "red" → red, scarlet, burgundy…; "XXL" → xxl, 2xl.
- **Tags are not filters** (3,122 free values). They help through the embedding and the keyword index.
- The **chatbot's language model** extracts the filters and a clean semantic query in one tool call with a strict schema built from the attribute schema. A server-side validator drops any value that isn't in the schema.
- Exact SKU (15 digits) → a direct lookup, no search.

### FR-4: Hybrid retrieval
- Dense top 100 and keyword top 100, both **inside the hard filters**, fused with **RRF (k = 60)**. One SQL round trip.
- When filters leave fewer than ~2,000 entries, use an exact vector scan, so a strict filter never returns too few results.
- If nothing matches, relax filters one step at a time (style → material/pattern → price +20% → colour → size) and tell the shopper what was relaxed.

### FR-5: Ranking and business rules
- Hide out-of-stock items unless the shopper asks.
- **Collapse to one card per product.** The best-matching colour wins, and the card shows "also in N colours".
- Limit repetition of one product type in broad queries. (v1's brand diversity cap doesn't apply: there is one supplier.)
- Optional cross-encoder reranker (`bge-reranker-base`, CPU) on the top 50, kept only if it improves NDCG@10 by ≥ 0.03.
- Cold start: text relevance + rating at launch. Exposure slots for new items once there is traffic.

### FR-6: Freshness (new in v2)
- **Stock** from Odoo by read-only SQL every 30 minutes (configurable; changed 2026-12-11 from 2), payload-only.
- **Shop sync:** the index follows the Saleor `women` channel for **new, renamed and removed products** and **prices**. Nightly for now, configurable.
- **Price shown = the Saleor `women` price**, what checkout charges. Odoo/Saleor price differences are reported, not hidden.
- The chat checks live Saleor stock for the cards it shows.

### FR-7: Grounded chatbot answers (new in v2)
- Product cards (name, image, colour, price, sizes in stock) come **from the index**, never from the language model.
- The model's reply may only reference products in the current results, and must not state prices, stock counts or delivery promises. Guards strip anything that does.
- Follow-ups ("in blue", "cheaper", "the second one in L?") keep the active filters in the session.

## 4. Architecture and stack

```
OFFLINE / UPDATES
catalog.csv + attribute schema ─┐
id_map (shop ids) ──────────────┼─> Indexer ──> PRISM_Product_Search (PostgreSQL + pgvector)
Saleor women channel (public) ──┤      (entries, embeddings,     (vectors + full text + metadata)
Odoo stock (read-only SQL) ─────┘       hashes, versions)

ONLINE
Shopper ─> chat widget ─> chat service ─(tool call: query + filters)─> search API ─> PRISM_Product_Search
                               │                                            (filters, dense + keyword, RRF,
                               └─ language model (LiteLLM gateway)           collapse to product)
```

| Layer | Choice |
|---|---|
| API and ingestion | Python 3.12, FastAPI, pandas |
| Database / index | **PostgreSQL + pgvector + pg_trgm**, database `PRISM_Product_Search` in an existing PostgreSQL (development on .26, later .173) |
| Embedding model | **`google/embeddinggemma-2`** (768 dims, description included), chosen 2026-12-11 by a test on our own 40 queries (hybrid NDCG@10 0.687 vs Qwen3 0.644, bge-base 0.631; query p95 74 ms, ~4.7 GB RAM; `docs/specs/search_index.md` §7.3). Candidates were local models: `google/embeddinggemma-2` (2026, small, can also embed images later), `Qwen/Qwen3-Embedding-0.6B` (strongest small text model), `BAAI/bge-base-en-v1.5` (baseline). CPU only, no external embedding API. |
| Keyword | PostgreSQL full-text (`tsvector`); ParadeDB BM25 optional |
| Reranker | `BAAI/bge-reranker-base` (ONNX, CPU), optional |
| Chat | FastAPI + LangGraph, Redis session, Langfuse tracing, LiteLLM gateway |

**Why PostgreSQL rather than Qdrant (v1's Option A):** at 6k entries both are fast. PostgreSQL keeps filters, the id map, stock and logs in one SQL engine already run by the team, and needs no extra service.

## 5. Code structure (as built and planned; one folder per stage since 2026-12-11)

```
main.py             # one entry point: python main.py <stage> <step>
src/ingestion/      # Phase 1: dataset → catalog.csv + attribute_schema.json   (done)
src/shop_load/      # Phase 2: catalogue → Saleor + Odoo + stock + id_map       (done)
src/documents/ embeddings/ vectordb/ retrieval/ sync/ evaluation/
                    # WP4: search entries, model + cache, PRISM_Product_Search (build, swap), hybrid search + query
                    #      tool, stock refresh + shop sync + watch, model test + checks + verify (done)
src/api/            # WP5 search API: /v1/search, /v1/lookup, /v1/styles/{id}, /v1/facets
src/llm/, src/prompts/   # WP6 chat service: SSE chat, tool call, grounding guards
storefront widget   # WP7: chat widget + proxy route in the women storefront (:8302)
evals/              # WP8: golden queries (seeded by WP4's model-test queries), run_eval
```

## 6. Metrics and acceptance

Retrieval (did the right product reach the pool?) is measured separately from ranking (is the best product in the top 3–10?).

| Stage | Metric | MVP | Production |
|---|---|---|---|
| Retrieval | Recall@50 | ≥ 0.85 | ≥ 0.92 |
| Ranking | NDCG@10 | ≥ 0.70 | ≥ 0.78 |
| Exact code | SKU top-1 hit rate | ≥ 0.99 | ≥ 0.99 |
| Coverage | Zero-result rate (true no-match excluded) | < 3% | < 2% |
| No-match honesty | Correct "we don't carry this" | ≥ 0.90 | ≥ 0.95 |
| Query understanding | Filter extraction exact match per query / field | ≥ 0.85 / 0.95 | ≥ 0.90 / 0.97 |
| Value mapping | Recall of expected filter values ("red" → every red shade) | ≥ 0.85 | ≥ 0.92 |
| Grounding | Invented products / wrong price or stock statements | **0 / 0** | **0 / 0** |
| Latency | Search API p95; full chat turn p95 | < 300 ms; < 6 s | < 200 ms; < 5 s |
| Online | Card CTR, add-to-cart from chat, conversion | baseline | significant lift in A/B (10%) |

**Where the index stands (WP4, 2026-12-11):** on the 40 reviewed seed queries, hybrid search scores **Recall@50 0.810 and NDCG@10 0.687**, below the MVP targets above. SKU lookup is exact, and the hybrid SQL takes 34 ms p95. These numbers come from search alone: no query understanding (filters, synonyms), no reranker, and a small seed set rather than WP8's golden set. Those three come next and decide whether MVP is met (`docs/specs/search_index.md` §7.3, §9.1).

## 7. Rollout

| Step | Scope | Status |
|---|---|---|
| Phase 1 | Dataset → catalogue + attribute schema | **Done** (2026-12-08) |
| Phase 2 | Load into Saleor (`women` channel, images) and Odoo, seed stock | **Done**, verified 20/20 |
| — | Women storefront on .76:8302; women order routing; prism-sync women product sync | **Done** |
| WP4 | Search index on .26: model test, build, stock refresh, shop sync, query tool | **Built 2026-12-11** (`docs/specs/search_index.md`) |
| WP5–WP8 | Search API, chat service, widget, full eval | Planned |
| Hardening | Reranker, BM25 spike, synonym tuning from logs, load test | After MVP |
| Production | Move to .173, monitoring, A/B test, voice tool, image search, fine-tuning after 50k interactions | Later |

## 8. What changed from v1.0

| v1.0 (PDF) | v2.0 | Why |
|---|---|---|
| 67,000-product client CSV | Open dataset: 2,938 products, 6,186 colour entries, 20,766 SKUs | Data source changed (2026-12-08) |
| One entry per product | One entry per **product + colour**, one card per product | "Black dress" must find the black version |
| Cleaning: strip HTML, normalise, deduplicate | No cleaning, only flattening + INR prices | The dataset is already clean |
| Card text: title, brand, category, colour/size/material, short description | All descriptive fields incl. description and tags; no brand | One supplier for everything; the text fits the models |
| Qdrant recommended | PostgreSQL + pgvector in an existing PostgreSQL | One SQL engine, no new service |
| BM25 | PostgreSQL full-text first, BM25 optional | RRF uses ranks; small difference at 6k entries |
| `bge-base` embeddings | EmbeddingGemma 2, chosen by test over Qwen3-Embedding-0.6B and bge-base | Newer local models exist; CPU-only hardware |
| Separate parser + cache | The chatbot's language model extracts filters in a tool call, validated against the generated schema | One mechanism for parsing, follow-ups and clarification |
| Filters `color == "red"` | Several values with OR, from the generated schema | Values are free text (716 colours) |
| Brand diversity cap | Product-type repetition cap; collapse per product | No brands |
| Search only | Search + grounded chatbot + freshness from Odoo/Saleor | The product is a shopping chatbot |
| < 200 ms end to end | Search API < 150 ms (no reranker); chat turn < 5 s | A chat turn includes language-model calls |

## 9. Open questions

| ID | Question |
|---|---|
| OQ-04 | Which models and rate limits does the LiteLLM gateway offer? (chat service) |
| OQ-07 | Public domain for the women storefront (image URLs are a setting, so a domain change needs no re-index) |
| OQ-08 | Is the schema threshold of 800 values right, and is multi-value OR accepted? |
| OQ-10 | Should prism-sync sync per-size/colour `price_extra` edits? (out of WP4; mismatches are reported) |
| — | Will the client's own catalogue replace the open dataset later? |
| — | Scheduling of index jobs on .173 (cron or systemd) |
