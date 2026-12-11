"""``data/processed/id_map.csv``: one row per SKU, upserted by steps 2 and 4 (docs/specs/shop_load.md §7)."""

from __future__ import annotations

import csv
import os
from datetime import datetime, timezone
from pathlib import Path

COLUMNS = ["sku", "product_id", "colourway_key", "saleor_product_id", "saleor_variant_id", "saleor_slug",
           "odoo_template_id", "odoo_product_id", "loaded_at", "source_commit"]


def load(path: str | Path) -> dict[str, dict]:
    path = Path(path)
    if not path.exists():
        return {}
    with open(path, encoding="utf-8", newline="") as f:
        return {row["sku"]: row for row in csv.DictReader(f)}


def upsert(path: str | Path, updates: dict[str, dict], source_commit: str) -> int:
    """Merge ``updates`` (sku -> some columns) into the file; write sorted by SKU.
    Returns the number of rows in the file."""
    rows = load(path)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for sku, values in updates.items():
        row = rows.setdefault(sku, {c: "" for c in COLUMNS} | {"sku": sku})
        changed = any(str(values[k]) != row.get(k, "") for k in values)
        row.update({k: str(v) for k, v in values.items()})
        if changed or not row.get("loaded_at"):
            row["loaded_at"] = now
        row["source_commit"] = source_commit
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for sku in sorted(rows):
            writer.writerow({c: rows[sku].get(c, "") for c in COLUMNS})
    os.replace(tmp, path)
    return len(rows)
