"""The local ``PRISM_Product_Search`` database (wp4_index.md §4).

``init-db`` creates the tables that do not depend on the embedding model. A version table
(``search.colourway_doc_v<N>``, whose ``embedding`` dimension is the model's) and the
``search.colourway_doc_live`` view are created by ``build`` and ``swap``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

BASE_DDL = [
    "CREATE SCHEMA IF NOT EXISTS search",
    """CREATE TABLE IF NOT EXISTS search.id_map (
         sku text PRIMARY KEY,
         product_id text NOT NULL,
         colourway_key text NOT NULL,
         saleor_product_id text, saleor_variant_id text, saleor_slug text,
         odoo_template_id bigint, odoo_product_id bigint,
         source text NOT NULL DEFAULT 'catalog' CHECK (source IN ('catalog', 'shop')),
         loaded_at timestamptz, source_commit text)""",
    "CREATE INDEX IF NOT EXISTS id_map_colourway_idx ON search.id_map (colourway_key)",
    "CREATE INDEX IF NOT EXISTS id_map_saleor_product_idx ON search.id_map (saleor_product_id)",
    """CREATE TABLE IF NOT EXISTS search.variant_stock (
         sku text PRIMARY KEY,
         doc_id text NOT NULL,
         size text NOT NULL,
         quantity_free numeric NOT NULL,
         as_of timestamptz NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS variant_stock_doc_idx ON search.variant_stock (doc_id)",
    """CREATE TABLE IF NOT EXISTS search.embedding_cache (
         model text NOT NULL,
         content_hash text NOT NULL,
         embedding real[] NOT NULL,
         created_at timestamptz NOT NULL DEFAULT now(),
         PRIMARY KEY (model, content_hash))""",
    """CREATE TABLE IF NOT EXISTS search.index_version (
         version int PRIMARY KEY,
         model text NOT NULL, dim int NOT NULL,
         template_version int NOT NULL, schema_hash text NOT NULL,
         catalog_sha256 text NOT NULL, id_map_sha256 text NOT NULL,
         docs int, re_embedded int,
         started_at timestamptz, finished_at timestamptz, status text,
         live boolean NOT NULL DEFAULT false)""",
]

BASE_TABLES = ["id_map", "variant_stock", "embedding_cache", "index_version"]


def connect(dsn: str):
    import psycopg
    # autocommit: every ``with conn.transaction()`` block commits on its own, so the embedding
    # cache keeps each finished chunk even if a long run is stopped
    return psycopg.connect(dsn, application_name="prism-search-index", connect_timeout=10, autocommit=True)


def init_db(conn) -> list[str]:
    """Create the schema and the model-independent tables (idempotent). Returns the tables present."""
    with conn.transaction(), conn.cursor() as cur:
        for stmt in BASE_DDL:
            cur.execute(stmt)
    return existing_tables(conn)


def existing_tables(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'search' "
                    "ORDER BY table_name")
        return [r[0] for r in cur.fetchall()]


def live_version(conn) -> tuple[int, str, str] | None:
    """(version, model, table) of the live index version, or None when nothing is live."""
    with conn.cursor() as cur:
        cur.execute("SELECT version, model FROM search.index_version WHERE live")
        rows = cur.fetchall()
    if len(rows) != 1:
        if len(rows) > 1:
            raise RuntimeError(f"{len(rows)} versions marked live in search.index_version")
        return None
    version, model = rows[0]
    return version, model, f"colourway_doc_v{version}"
