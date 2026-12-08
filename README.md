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
and `stats.json` from the commit above into `data/raw/livostyle/` (not `thumbnails/`). File hashes are listed in
`data/raw/livostyle/SOURCE.md`.

## Layout

```
src/common/        logger_config.py, csv_io.py   shared helpers
src/catalog/       config/config.json, flatten.py, schema_generator.py, pipeline.py
tests/catalog/     unit tests + full run on the snapshot
```
