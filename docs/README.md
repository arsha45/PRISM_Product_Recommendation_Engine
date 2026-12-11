# Docs

| Folder | What | Read when |
|---|---|---|
| `prd/requirements.md` | PRD v2: what the product must do, metrics and targets | First |
| `prd/architecture.md` | Architecture and design (v2.3): components, retrieval, chat, rollout, work packages (§14) | Second; its header gives the current status |
| `specs/ingestion.md` | Phase 1: dataset → `catalog.csv` + `attribute_schema.json` (`src/ingestion/`) | Working on the catalogue |
| `specs/shop_load.md` | Phase 2: catalogue → Saleor + Odoo on .76 (`src/shop_load/`) | Working on the shop load |
| `specs/search_index.md` | WP4: the search index on .26 (`src/documents/` … `src/evaluation/`), decisions D-1–D-20, as-built results | Working on search |
| `reference/prism_sync.md` | How prism-sync keeps Odoo and Saleor in step | Anything that touches Odoo or Saleor |
| `runs/phase_2/` | The Phase 2 run reports and the pre-load channel baseline (read by `shop-load verify`) | Checking what the load did |
| `prd/archive/prd_v1.pdf` | PRD v1 (67,000-product client CSV), kept as history | Rarely |

New run reports go to `reports/` (local only, gitignored). The handoff-prompt appendices in the specs are kept as
they were used, so their paths and commands are the old ones (`src/loader/`, `python3 -m src.search_index.run` …).
