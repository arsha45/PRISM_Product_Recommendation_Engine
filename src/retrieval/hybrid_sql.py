"""The one-statement hybrid SQL (docs/specs/search_index.md §8, architecture §8.2). PURE (builds strings).

Every list reads the table itself with the hard filters, so each uses its index: dense (HNSW, or an exact
scan), full text (GIN on ``lex_tsv``) and a ``pg_trgm`` name list when full text is short. At most
``max_colourways_per_product`` entries per product per list, fused with RRF.
"""

from __future__ import annotations

import re

import numpy as np

RELATION = re.compile(r"search\.(colourway_doc_live|colourway_doc_v\d+)")


TRGM_WHEN_FEWER_THAN = 10                                    # same rule as the model test


def _ranked(name: str, source: str, order: str) -> str:
    """A list CTE: at most %(maxcw)s entries per product, top %(n)s, ranked 1..n."""
    return (f"{name} AS (SELECT doc_id, row_number() OVER (ORDER BY {order}, doc_id) AS r FROM "
            f"(SELECT *, row_number() OVER (PARTITION BY product_id ORDER BY {order}, doc_id) AS pr FROM {source}) x "
            f"WHERE pr <= %(maxcw)s{{extra}} ORDER BY {order}, doc_id LIMIT %(n)s)")


def search_sql(relation: str, conds: list[str], *, exact: bool, mode: str) -> str:
    """One statement. Every list reads the table itself with the filters, so each can use its index
    (HNSW, GIN on ``lex_tsv``, trigram GIN on ``name``); the name list runs only when the full-text
    list is short (a one-time filter, otherwise it is not scanned at all)."""
    if not RELATION.fullmatch(relation):
        raise ValueError(f"bad relation {relation!r}")
    where = " AND ".join(conds) or "true"
    dense_on, lex_on = mode in ("hybrid", "dense"), mode in ("hybrid", "lexical")
    ctes, lists = [], []
    if dense_on:
        order = "" if exact else " ORDER BY embedding <=> %(q)s::vector LIMIT %(raw)s"   # HNSW needs ORDER BY … LIMIT
        ctes.append(f"dense_raw AS MATERIALIZED (SELECT doc_id, product_id, embedding <=> %(q)s::vector AS dist "
                    f"FROM {relation} WHERE {where}{order})")
        ctes.append(_ranked("dense", "dense_raw", "dist").format(extra=""))
        lists.append("SELECT doc_id, r, 'd' AS src FROM dense")
    if lex_on:
        ctes.append(_ranked("lex", f"(SELECT doc_id, product_id, ts_rank_cd(lex_tsv, tsq) AS s "
                                   f"FROM {relation}, websearch_to_tsquery('english', %(t)s) tsq "
                                   f"WHERE {where} AND lex_tsv @@ tsq) a", "s DESC").format(extra=""))
        ctes.append(_ranked("trgm", f"(SELECT doc_id, product_id, word_similarity(%(t)s, name) AS s FROM {relation} "
                                    f"WHERE (SELECT count(*) FROM lex) < %(trgm_below)s AND {where} "
                                    f"AND %(t)s <%% name) a", "s DESC").format(extra=""))
        lists += ["SELECT doc_id, r, 'l' AS src FROM lex", "SELECT doc_id, r, 't' AS src FROM trgm"]
    ctes.append("fused AS (SELECT doc_id, sum(1.0 / (%(k)s + r)) AS rrf, "
                "min(r) FILTER (WHERE src = 'd') AS dr, min(r) FILTER (WHERE src = 'l') AS lr, "
                "min(r) FILTER (WHERE src = 't') AS tr "
                f"FROM ({' UNION ALL '.join(lists)}) u GROUP BY doc_id)")
    return ("WITH " + ",\n".join(ctes) +
            f"\nSELECT d.doc_id, d.product_id, d.name, d.colour_name, d.price_inr, d.sizes_in_stock, d.colour_count, "
            f"d.saleor_slug, d.image_path, d.in_stock, fu.dr, fu.lr, fu.tr, fu.rrf "
            f"FROM fused fu JOIN {relation} d USING (doc_id) ORDER BY fu.rrf DESC, fu.doc_id LIMIT %(out)s")


def vector_literal(vec: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.8g}" for x in vec) + "]"
