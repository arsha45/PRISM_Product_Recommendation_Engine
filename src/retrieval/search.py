"""Run a search on an index table: SKU lookup or hybrid search (docs/specs/search_index.md §8).

Used by the ``query`` command, by the §9 checks (query smoke and the P-6 gate run through this exact
path) and, later, by the WP5 search API. Read-only.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import numpy as np

from src.retrieval.filters import filter_sql
from src.retrieval.hybrid_sql import RELATION, TRGM_WHEN_FEWER_THAN, search_sql, vector_literal

SKU = re.compile(r"^\d{15}$")


VIEW = "search.colourway_doc_live"


CARD_COLUMNS = ["doc_id", "product_id", "name", "colour_name", "price_inr", "sizes_in_stock", "colour_count",
                "saleor_slug", "image_path", "in_stock", "dense_rank", "keyword_rank", "name_rank", "rrf"]


@dataclass
class Result:
    rows: list[dict]
    filtered: int | None = 0          # entries left by the hard filters (None: not counted, no filters)
    scan: str = ""                    # "exact" | "hnsw" | "sku" | "-"
    sql_ms: float = 0.0
    embed_ms: float = 0.0
    warnings: list[str] = field(default_factory=list)


def lookup_sku(conn, sku: str, relation: str = VIEW) -> Result:
    if not RELATION.fullmatch(relation):
        raise ValueError(f"bad relation {relation!r}")
    t0 = time.monotonic()
    with conn.cursor() as cur:
        cur.execute(f"SELECT doc_id, product_id, name, colour_name, price_inr, sizes_in_stock, colour_count, "
                    f"saleor_slug, image_path, in_stock, NULL, NULL, NULL, 1.0 FROM {relation} "
                    f"WHERE %s = ANY(codes)", (sku,))
        rows = [dict(zip(CARD_COLUMNS, r)) for r in cur.fetchall()]
    return Result(rows, len(rows), "sku", (time.monotonic() - t0) * 1000)


def search(conn, text: str, qvec: np.ndarray | None, filters: dict, retrieval: dict, *, relation: str = VIEW,
           mode: str = "hybrid", include_out_of_stock: bool = False) -> Result:
    """``filters`` must come from ``clean_filters``. ``qvec`` is needed unless ``mode == 'lexical'``."""
    if mode not in ("hybrid", "dense", "lexical"):
        raise ValueError(f"bad mode {mode!r}")
    if not RELATION.fullmatch(relation):
        raise ValueError(f"bad relation {relation!r}")
    conds, params = filter_sql(filters, include_out_of_stock)
    per_list = retrieval["per_list"]
    t0 = time.monotonic()
    with conn.transaction(), conn.cursor() as cur:
        filtered = None
        if filters:     # only real filters can leave few rows; without them it is always HNSW (§8)
            cur.execute(f"SELECT count(*) FROM {relation} WHERE {' AND '.join(conds) or 'true'}", params)
            filtered = cur.fetchone()[0]
        exact = filtered is not None and filtered < retrieval["exact_scan_below"]
        if mode != "lexical" and not exact:
            # a small ef_search keeps the planner on the HNSW index; iterative scans still fill the LIMIT
            cur.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
            cur.execute(f"SET LOCAL hnsw.ef_search = {int(retrieval['hnsw_ef_search'])}")
        params |= {"t": text, "n": per_list, "raw": per_list * 3, "out": per_list * 3,
                   "maxcw": retrieval["max_colourways_per_product"], "k": retrieval["rrf_k"],
                   "trgm_below": TRGM_WHEN_FEWER_THAN}
        if mode != "lexical":
            params["q"] = vector_literal(qvec)
        cur.execute(search_sql(relation, conds, exact=exact, mode=mode), params)
        rows = [dict(zip(CARD_COLUMNS, r)) for r in cur.fetchall()]
    scan = "-" if mode == "lexical" else ("exact" if exact else "hnsw")
    return Result(rows, filtered, scan, (time.monotonic() - t0) * 1000)
