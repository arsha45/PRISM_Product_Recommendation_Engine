"""Writes to ``PRISM_Product_Search``: version rows (with the A/B/C keyword text), stock and the shop rows of
the id map. Used by ``build`` and ``shop-sync`` (docs/specs/search_index.md §6.1, §6.3)."""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np

from src.documents.desired_state import Doc, SaleorVariant
from src.vectordb.versions import version_ddl, version_indexes


def write_stock(conn, stock: dict[str, float], sku_doc: dict[str, str], sku_size: dict[str, str]) -> int:
    """Replace ``search.variant_stock`` for the indexed SKUs (missing in Odoo → 0)."""
    now = datetime.now(timezone.utc)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM search.variant_stock")
        with cur.copy("COPY search.variant_stock (sku, doc_id, size, quantity_free, as_of) FROM STDIN") as cp:
            for sku, doc in sku_doc.items():
                cp.write_row((sku, doc, sku_size[sku], stock.get(sku, 0.0), now))
    return len(sku_doc)


def write_shop_id_map(conn, docs: list[Doc], variants: dict[str, SaleorVariant]) -> int:
    """Replace the ``source = 'shop'`` rows of ``search.id_map`` (SKUs added in Odoo after the load, D-11)."""
    now = datetime.now(timezone.utc)
    rows = [(s, d.entry.product_id, d.entry.doc_id, variants[s].product_id, variants[s].variant_id, variants[s].slug,
             now) for d in docs for s in d.entry.codes if s in d.shop_skus]
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM search.id_map WHERE source = 'shop'")
        cur.executemany("INSERT INTO search.id_map (sku, product_id, colourway_key, saleor_product_id, "
                        "saleor_variant_id, saleor_slug, source, loaded_at) VALUES (%s, %s, %s, %s, %s, %s, 'shop', %s)",
                        rows)
    return len(rows)


ROW_COLUMNS = ("doc_id, product_id, source, saleor_product_id, saleor_slug, name, colour_name, attrs, price_inr, "
               "price_max_inr, variant_prices, rating, review_count, sizes, sizes_in_stock, in_stock, variant_ids, "
               "image_path, colour_count, codes, embed_text, lex_tsv, embedding, content_hash, embed_model, "
               "schema_hash, created_at, saleor_updated_at")


def insert_rows(cur, table: str, docs: list[Doc], matrix: np.ndarray, model: str, schema_hash: str) -> None:
    """COPY documents into a version table, then fill ``lex_tsv`` (weights A/B/C)."""
    from psycopg.types.json import Jsonb
    with cur.copy(f"COPY search.{table} ({ROW_COLUMNS}) FROM STDIN") as cp:
        for d, vec in zip(docs, matrix):
            e, f = d.entry, d.entry.fields
            cp.write_row((
                e.doc_id, e.product_id, e.source, d.saleor_product_id, d.saleor_slug, d.name, e.colour_name,
                Jsonb(d.attrs), min(d.variant_prices.values()), max(d.variant_prices.values()),
                Jsonb(d.variant_prices), f.get("rating") or None, f.get("review_count") or None, e.sizes,
                d.sizes_in_stock, bool(d.sizes_in_stock), Jsonb(d.variant_ids), d.image_path, e.colour_count,
                e.codes, d.text, "", "[" + ",".join(f"{x:.8g}" for x in vec) + "]", d.hash, model,
                schema_hash, f.get("created_at") or d.created_at or None, d.saleor_updated_at or None))
    cur.execute("CREATE TEMP TABLE IF NOT EXISTS build_lex (doc_id text PRIMARY KEY, a text, b text, c text) "
                "ON COMMIT DROP")
    cur.execute("TRUNCATE build_lex")
    with cur.copy("COPY build_lex (doc_id, a, b, c) FROM STDIN") as cp:
        for d in docs:
            cp.write_row((d.entry.doc_id, d.lex.get("A", ""), d.lex.get("B", ""), d.lex.get("C", "")))
    cur.execute(f"""UPDATE search.{table} t SET lex_tsv =
                      setweight(to_tsvector('english', coalesce(l.a, '')), 'A') ||
                      setweight(to_tsvector('english', coalesce(l.b, '')), 'B') ||
                      setweight(to_tsvector('english', coalesce(l.c, '')), 'C')
                    FROM build_lex l WHERE l.doc_id = t.doc_id""")


def write_version(conn, table: str, docs: list[Doc], matrix: np.ndarray, model: str, schema_hash: str,
                  build_cfg: dict, dim: int) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(f"SET LOCAL maintenance_work_mem = '{build_cfg['maintenance_work_mem']}'")
        cur.execute(version_ddl(table, dim))
        # inline, not TOAST: exact scans read every embedding (measured 19 → 5 ms over 5,900 rows)
        cur.execute(f"ALTER TABLE search.{table} ALTER COLUMN embedding SET STORAGE PLAIN")
        insert_rows(cur, table, docs, matrix, model, schema_hash)
        for stmt in version_indexes(table, build_cfg["hnsw"]):
            cur.execute(stmt)
        cur.execute(f"ANALYZE search.{table}")
