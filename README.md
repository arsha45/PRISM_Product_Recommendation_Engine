# PRISM Product Recommendation

Hybrid semantic product search for the PRISM women's fashion channel. Design docs are in [`docs/`](docs/)
(reading order in [`docs/README.md`](docs/README.md)).

Every stage runs through one entry point, `python main.py <stage> <step>`: `ingestion`, `shop-load` and `search`.
`python main.py search --help` lists a stage's steps.

## Ingestion (Phase 1): dataset → catalogue

Turns the pinned [Livostyle open catalogue](https://github.com/arturayupov/womens-fashion-catalog-open-data)
(commit `0ce98ce`, MIT) into one row per SKU plus the chatbot's filter schema. Spec: [`docs/specs/ingestion.md`](docs/specs/ingestion.md).

| Output | What |
|---|---|
| `data/processed/catalog.csv` | 20,766 rows (one per SKU) from 2,938 products, columns as in `config/ingestion.json` |
| `data/processed/attribute_schema.json` | Filter schema: `number_range`, `enum` (lower-cased values) or `string` per attribute |
| `logs/catalog/` | `pipeline_<timestamp>.log` (DEBUG) and `run_summary_<timestamp>.json` |

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

python main.py ingestion \
    --input      data/raw/livostyle/products.json \
    --config     config/ingestion.json \
    --output-dir data/processed \
    [--verbose]

pytest tests/ingestion -q
```

The pipeline exits 0 only when every check in `docs/specs/ingestion.md` §6 passes.

`data/` and `logs/` are not committed. To get the snapshot, copy `data/products.json`, `collections.json`
and `stats.json` from the commit above into `data/raw/livostyle/` (not `thumbnails/`), for example:

```bash
C=0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f; mkdir -p data/raw/livostyle
for f in products collections stats; do
  curl -sSfL -o data/raw/livostyle/$f.json \
    https://raw.githubusercontent.com/arturayupov/womens-fashion-catalog-open-data/$C/data/$f.json
done
chmod 444 data/raw/livostyle/*.json
```

Expected SHA-256 (`sha256sum data/raw/livostyle/*.json`):

| File | SHA-256 |
|---|---|
| `products.json` | `f2654d2531fea3a9bfaeed244d635c361be14457fd7d7daf6720dc425f9b2a21` |
| `collections.json` | `9aff5d2a27bc9dd8a1f8d8568440e6dc0a641eca2a53cb502bd643f6df151f1d` |
| `stats.json` | `0ed61c588aa556034025508170c0c2c516bb7bafc5e29082c2a2dbfac17cdffc` |

Then write `data/raw/livostyle/SOURCE.md` with the repository URL, the commit, the dataset sync date
(2026-10-18T06:02:35Z), the copy date, the MIT licence (Copyright (c) 2026 Arcada LLC, d/b/a Livostyle) and the
hashes above.

Phase 1 output on this snapshot: `catalog.csv` SHA-256 `903add53ea01784cf40d17f45674191c969ab575a30abe7f5e143d5c7ada3824`.

## Shop load (Phase 2): catalogue → Saleor + Odoo (done 2026-12-08)

Loads `catalog.csv` into Saleor and Odoo on the .76 server and seeds stock. Spec and decisions:
[`docs/specs/shop_load.md`](docs/specs/shop_load.md).

| System | What is loaded |
|---|---|
| Saleor | `women` channel (INR, settings copied from `online`), Women category tree (90 categories), 3 product types, 10 `w-*` attributes, 2,938 products, 20,766 variants, 14,102 images (2,719 colour images assigned to their variants), listed in `women` only |
| Odoo | `All / Women` category tree, `W *` attributes, 2,938 templates (external id `prism_women.tmpl_<product_id>`), 20,766 variants (`default_code` = SKU), per-variant prices via `price_extra`, seeded stock in warehouse S010 (3,159 SKUs at 0) |
| Stock | Odoo S010 → prism-sync stock worker → Saleor warehouse `prism-central-dc` |
| `data/processed/id_map.csv` | One row per SKU: Saleor and Odoo ids (not committed) |

Last `verify`: 20/20 checks pass ([`docs/runs/phase_2/phase_2_verify_20261208_224446.md`](docs/runs/phase_2/phase_2_verify_20261208_224446.md)).

Every step is a dry run unless given `--apply`, is idempotent, and writes a report to `reports/`. Settings go
in `.env` (names in [`.env.example`](.env.example); never committed).

```bash
python main.py shop-load server-checks                       # read-only checks of the .76 server
python main.py shop-load plan                                # read-only plan + baseline of the other channels
python main.py shop-load saleor-setup     [--apply]
python main.py shop-load saleor-products  [--apply] [--pilot | --handles a,b | --limit N]
python main.py shop-load saleor-media     [--apply] [--pilot | --handles … | --limit N] [--workers 4]
python main.py shop-load odoo-prepare     [--apply] [--d17-confirmed]
python main.py shop-load odoo-products    [--apply] [--d17-confirmed] [--pilot | --handles … | --limit N]
python main.py shop-load odoo-stock       [--apply] [--pilot | --handles … | --limit N]
python main.py shop-load verify                              # read-only: every check in docs/specs/shop_load.md §8

pytest tests/shop_load tests/clients -q                       # fakes only, no live calls
```

## Live on .76 beyond this repo (2026-12-08)

| What | Where |
|---|---|
| Women storefront at `http://172.27.133.76:8302/` | `/opt/prism-storefront`, branch `feat/women-storefront` (commit `f2f98f3d`: per-channel navbar); env `.env.women`; systemd unit `prism-storefront-women` |
| "Women" item (6 sub-categories) in the Saleor `navbar` menu | Saleor; shown only on 8302 |
| Women orders → Odoo sale orders (team 1, pricelist 1) | `~/Desktop/prism-sync/deploy/order-worker.json` (not in git) |
| New or changed Odoo products under `All / Women` → Saleor `women` channel, built like the loader's products | prism-sync `main` commit `c238cdc`; Odoo parameter `prism_sync.product_sync.women_categ_id` = 22 (D-17's `exclude_categ_id` = 22 stays as the fallback when it is unset) |

Known gaps: a per-size/colour `price_extra` change in Odoo does not trigger the product sync (only product and
template edits do); storefront product pages are cached for up to an hour unless Saleor webhooks revalidate them.

## Search index (WP4, built 2026-12-11)

Spec and as-run results: [`docs/specs/search_index.md`](docs/specs/search_index.md). Runs on .26 (later .173) with a new
`PRISM_Product_Search` database in the existing PostgreSQL. It reads Saleor's public API and Odoo stock (read-only) on .76,
and never writes to either. The model test chose `google/embeddinggemma-2`. Index version 2 is live: one entry per product +
colour (6,186), hybrid search (meaning + keywords, RRF), every §9 check passing. Requirements:
[`docs/prd/requirements.md`](docs/prd/requirements.md) (PRD v2; the PDF is v1).

```bash
pip install -r requirements.txt -r requirements-index.txt     # torch from the CPU index, see requirements-index.txt
python main.py search query "red midi dress" --filters '{"price_inr": {"$lte": 3000}}'   # try searches (no text: a prompt)
python main.py search stock          # Odoo free stock → live index
python main.py search shop-sync      # new, renamed, removed products and prices from the shop
python main.py search verify         # every check, read-only
python main.py search watch          # stock every SEARCH_STOCK_EVERY_MINUTES (30), shop-sync nightly; Ctrl-C stops
```

The loader's `verify` outbox check was updated for the women product sync (D-20): women rows are expected, rows that cross between `women` and the other channels fail (see `docs/specs/shop_load.md` §8).

## Layout

One folder per pipeline stage. Tests mirror `src/` (`tests/retrieval/test_filters.py` tests `src/retrieval/filters.py`).

```
main.py                 the one entry point: python main.py <stage> <step>
config/                 ingestion.json, shop_load.json, search.json (run settings; secrets stay in .env)
src/
  ingestion/            dataset JSON → catalog.csv + attribute_schema.json: flatten, attribute_schema, checks, pipeline
  shop_load/            catalogue → Saleor + Odoo (ran on .76): plan/ (model, build_plan, slugs), saleor/ (setup,
                        products, media, read), odoo/ (products, stock), id_map, preview, server_checks, verify
  documents/            one search entry per product + colour: entry, from_catalog, from_shop, text, desired_state
  embeddings/           embedder (model on CPU), cache (search.embedding_cache), memory_guard
  vectordb/             PRISM_Product_Search: connection, schema (init-db), versions, writes, build, swap, id_map_load
  retrieval/            filters, hybrid_sql, search, cards, query (the `query` command)
  sync/                 keeping the index fresh: stock, shop_sync, watch
  evaluation/           metrics, seed_queries, model_test, index_checks, verify, server_checks
  clients/              outside systems: saleor_public (no token), saleor_admin (token, shop_load only),
                        odoo_readonly (read-only SQL), odoo_rpc (XML-RPC, shop_load only)
  common/               settings (.env, repo root), logging_setup, files (CSV, SHA-256), report, keys
  cli/                  argument parsing per stage, called by main.py
tests/                  mirrors src/; fakes only, no live calls
evals/seed_queries/     the 40 reviewed test queries and their graded products
docs/                   prd/, specs/ (ingestion, shop_load, search_index), reference/, runs/phase_2/ (Phase 2 reports)
reports/  logs/         run reports and logs, local only (gitignored)
```

Later work packages add `src/api/` (WP5 search API), `src/llm/` and `src/prompts/` (WP6 chat).
