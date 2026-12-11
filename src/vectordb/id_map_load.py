"""``load-id-map``: ``data/processed/id_map.csv`` → ``search.id_map`` (docs/specs/search_index.md §4.2, D-11).

The file is checked against ``catalog.csv`` first (every SKU once, same product and colour).
Catalogue rows are replaced as a whole in one transaction; rows added by ``shop-sync``
(``source = 'shop'``) are kept.
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path

from src.common.files import read_csv, sha256_file
from src.common.keys import colourway_key
from src.common.report import SearchReport

logger = logging.getLogger(__name__)

COLUMNS = ["sku", "product_id", "colourway_key", "saleor_product_id", "saleor_variant_id", "saleor_slug",
           "odoo_template_id", "odoo_product_id", "loaded_at", "source_commit"]
REQUIRED = ["sku", "product_id", "colourway_key", "saleor_product_id", "saleor_variant_id", "saleor_slug"]


def read_id_map(path: str | Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"id_map.csv lacks columns {missing}")
        return list(reader)


def validate(rows: list[dict], catalog: dict[str, tuple[str, str]], expected_skus: int) -> list[str]:
    """Problems with the id map. ``catalog``: SKU -> (product_id, colour). PURE."""
    problems: list[str] = []
    by_sku: dict[str, dict] = {}
    dupes = 0
    for row in rows:
        if row["sku"] in by_sku:
            dupes += 1
        by_sku[row["sku"]] = row
    if dupes:
        problems.append(f"{dupes} duplicate SKUs")
    if len(rows) != expected_skus:
        problems.append(f"{len(rows)} rows, expected {expected_skus}")
    empty = [r["sku"] for r in rows if any(not r.get(c, "").strip() for c in REQUIRED)]
    if empty:
        problems.append(f"{len(empty)} rows with an empty required column (e.g. {empty[:3]})")
    missing = sorted(set(catalog) - set(by_sku))
    extra = sorted(set(by_sku) - set(catalog))
    if missing:
        problems.append(f"{len(missing)} catalogue SKUs not in id_map.csv (e.g. {missing[:3]})")
    if extra:
        problems.append(f"{len(extra)} id_map.csv SKUs not in the catalogue (e.g. {extra[:3]})")
    wrong = [sku for sku, (pid, colour) in catalog.items() if sku in by_sku and
             (by_sku[sku]["product_id"] != pid or by_sku[sku]["colourway_key"] != colourway_key(pid, colour))]
    if wrong:
        problems.append(f"{len(wrong)} SKUs whose product or colour differs from the catalogue (e.g. {wrong[:3]})")
    return problems


def load_catalog_keys(path: str | Path) -> dict[str, tuple[str, str]]:
    df = read_csv(path)
    return dict(zip(df["sku"], zip(df["product_id"], df["color"])))


def _int_or_none(value: str):
    value = (value or "").strip()
    return int(value) if value else None


def write(conn, rows: list[dict]) -> dict[str, int]:
    """Replace the catalogue rows of ``search.id_map`` in one transaction."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM search.id_map WHERE source = 'shop'")
        shop = cur.fetchone()[0]
        cur.execute("DELETE FROM search.id_map WHERE source = 'catalog'")
        deleted = cur.rowcount
        with cur.copy("COPY search.id_map (sku, product_id, colourway_key, saleor_product_id, saleor_variant_id, "
                      "saleor_slug, odoo_template_id, odoo_product_id, source, loaded_at, source_commit) "
                      "FROM STDIN") as copy:
            for r in rows:
                copy.write_row((r["sku"], r["product_id"], r["colourway_key"], r["saleor_product_id"],
                                r["saleor_variant_id"], r["saleor_slug"], _int_or_none(r["odoo_template_id"]),
                                _int_or_none(r["odoo_product_id"]), "catalog", r["loaded_at"] or None,
                                r["source_commit"] or None))
        cur.execute("SELECT count(*), count(DISTINCT colourway_key), count(DISTINCT product_id) "
                    "FROM search.id_map WHERE source = 'catalog'")
        n, colourways, products = cur.fetchone()
    return {"replaced": deleted, "catalogue rows": n, "colourways": colourways, "products": products,
            "shop rows kept": shop}


def run(config: dict, conn, report: SearchReport, *, dry_run: bool = False) -> None:
    path = Path(config["id_map"])
    report.set("id_map.csv SHA-256", f"`{sha256_file(path)}`")
    rows = read_id_map(path)
    catalog = load_catalog_keys(config["catalog"])
    problems = validate(rows, catalog, config["expected"]["skus"])
    report.check("id_map.csv matches catalog.csv", not problems, "; ".join(problems) or
                 f"{len(rows)} SKUs, each once, same product and colour as the catalogue")
    if problems:
        return
    if dry_run:
        report.count("rows that would be loaded", len(rows))
        return
    counts = write(conn, rows)
    for k, v in counts.items():
        report.count(k, v)
    exp = config["expected"]
    report.check("search.id_map counts",
                 counts["catalogue rows"] == exp["skus"] and counts["colourways"] == exp["colourways"]
                 and counts["products"] == exp["products"],
                 f"{counts['catalogue rows']} SKUs, {counts['colourways']} colourways, {counts['products']} products")
