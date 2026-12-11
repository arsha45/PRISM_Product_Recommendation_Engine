"""Index versions: one table ``search.colourway_doc_v<N>`` per build, the live one behind the view
``search.colourway_doc_live`` (docs/specs/search_index.md §4.2, §6.1)."""

from __future__ import annotations


def version_ddl(table: str, dim: int) -> str:
    return f"""CREATE TABLE search.{table} (
      doc_id text PRIMARY KEY, product_id text NOT NULL, source text NOT NULL,
      saleor_product_id text NOT NULL, saleor_slug text NOT NULL, name text NOT NULL, colour_name text NOT NULL,
      attrs jsonb NOT NULL, price_inr numeric(10,2) NOT NULL, price_max_inr numeric(10,2) NOT NULL,
      variant_prices jsonb NOT NULL, rating numeric(3,2), review_count int,
      sizes text[] NOT NULL, sizes_in_stock text[] NOT NULL, in_stock boolean NOT NULL,
      variant_ids jsonb NOT NULL, image_path text, colour_count int NOT NULL, codes text[] NOT NULL,
      embed_text text NOT NULL, lex_tsv tsvector NOT NULL, embedding vector({dim}) NOT NULL,
      image_embedding vector({dim}), content_hash text NOT NULL, embed_model text NOT NULL,
      schema_hash text NOT NULL, created_at timestamptz, saleor_updated_at timestamptz,
      updated_at timestamptz NOT NULL DEFAULT now())"""


def version_indexes(table: str, hnsw: dict) -> list[str]:
    return [
        f"CREATE INDEX ON search.{table} USING hnsw (embedding vector_cosine_ops) "
        f"WITH (m = {int(hnsw['m'])}, ef_construction = {int(hnsw['ef_construction'])})",
        f"CREATE INDEX ON search.{table} USING gin (lex_tsv)",
        f"CREATE INDEX ON search.{table} USING gin (name gin_trgm_ops)",
        f"CREATE INDEX ON search.{table} USING gin (codes)",
        f"CREATE INDEX ON search.{table} USING gin (attrs jsonb_path_ops)",
        f"CREATE INDEX ON search.{table} USING gin (sizes_in_stock)",
        f"CREATE INDEX ON search.{table} (price_inr)",
        f"CREATE INDEX ON search.{table} (product_id)",
    ]


def next_version(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT coalesce(max(version), 0) + 1 FROM search.index_version")
        n = cur.fetchone()[0]
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'search' "
                    "AND table_name LIKE 'colourway_doc_v%%'")
        taken = {int(r[0].rsplit("v", 1)[1]) for r in cur.fetchall() if r[0].rsplit("v", 1)[1].isdigit()}
    while n in taken:
        n += 1
    return n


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
