# PRISM Product Recommendation

Hybrid semantic product search for the PRISM women's fashion channel. Design docs are in [`docs/`](docs/).

## Phase 1: dataset load

Turns the pinned [Livostyle open catalogue](https://github.com/arturayupov/womens-fashion-catalog-open-data)
(commit `0ce98ce`, MIT) into one row per SKU plus the chatbot's filter schema. Spec: [`docs/phase_1.md`](docs/phase_1.md).

| Output | What |
|---|---|
| `data/processed/catalog.csv` | 20,766 rows (one per SKU) from 2,938 products, columns as in `src/catalog/config/config.json` |
| `data/processed/attribute_schema.json` | Filter schema: `number_range`, `enum` (lower-cased values) or `string` per attribute |
| `logs/catalog/` | `pipeline_<timestamp>.log` (DEBUG) and `run_summary_<timestamp>.json` |

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

python3 -m src.catalog.pipeline \
    --input      data/raw/livostyle/products.json \
    --config     src/catalog/config/config.json \
    --output-dir data/processed \
    [--verbose]

pytest tests/catalog -q
```

The pipeline exits 0 only when every check in `phase_1.md` §6 passes.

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

## Phase 2: catalogue load (draft)

Loads `catalog.csv` into Saleor (women channel, with images) and Odoo, and seeds stock. It runs on the .76
server from the handoff prompt at the end of [`docs/phase_2.md`](docs/phase_2.md). Settings go in `.env`
(see [`.env.example`](.env.example)).

## Layout

```
src/common/        logger_config.py, csv_io.py   shared helpers
src/catalog/       config/config.json, flatten.py, schema_generator.py, pipeline.py
tests/catalog/     unit tests + full run on the snapshot
```
