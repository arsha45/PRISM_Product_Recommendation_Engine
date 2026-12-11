"""Hybrid search on an index table (wp4_index.md §8, architecture §8.2).

Used by the ``query`` command, by the §9 checks (query smoke and the P-6 gate run through this
exact path) and, later, by the WP5 search API.

- A 15-digit query is a SKU: exact lookup on ``codes``.
- Otherwise one SQL statement: hard filters inside every list; a dense list (exact scan when the
  filters leave fewer than ``exact_scan_below`` rows, otherwise HNSW with iterative scans), a full-text
  list, and a ``pg_trgm`` name list when the full-text list is short; at most
  ``max_colourways_per_product`` entries per product in each list; RRF (k = 60).
- The caller collapses entries to one card per product (best colour wins).

Read-only.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import numpy as np

SKU = re.compile(r"^\d{15}$")
VIEW = "search.colourway_doc_live"
RELATION = re.compile(r"search\.(colourway_doc_live|colourway_doc_v\d+)")
RANGE_OPS = {"$eq": "=", "$lt": "<", "$gt": ">", "$gte": ">=", "$lte": "<="}
RANGE_COLUMNS = ("price_inr", "rating", "review_count")       # number_range columns stored in the table
TRGM_WHEN_FEWER_THAN = 10                                    # same rule as the model test
CARD_COLUMNS = ["doc_id", "product_id", "name", "colour_name", "price_inr", "sizes_in_stock", "colour_count",
                "saleor_slug", "image_path", "in_stock", "dense_rank", "keyword_rank", "name_rank", "rrf"]


# ------------------------------------------------------------------ filters (PURE)


def clean_filters(raw: dict | None, schema: dict, filter_columns: list[str]) -> tuple[dict, list[str]]:
    """Validate filters against attribute_schema.json (architecture §8.4).

    Enum columns (``filter_columns`` and ``size``) take a value or a list of values (any of them
    matches, D-19); unknown values are dropped with a warning. ``price_inr``, ``rating`` and
    ``review_count`` take ``{"$gte": 1000, "$lte": 3000}``-style ranges. ``sizes`` is read as ``size``.
    Returns (clean filters, warnings)."""
    enums = {c: set(v["rules"]["values"]) for c, v in schema.items()
             if v.get("type") == "enum" and (c in filter_columns or c == "size")}
    ranges = {c: set(v["rules"].get("operators", RANGE_OPS)) for c, v in schema.items()
              if v.get("type") == "number_range" and c in RANGE_COLUMNS}
    out: dict = {}
    warnings: list[str] = []
    for key, value in (raw or {}).items():
        col = "size" if key == "sizes" else key
        if col in ranges:
            if not isinstance(value, dict):
                warnings.append(f"{key}: expected a range like {{\"$lte\": 3000}}, got {value!r}; dropped")
                continue
            ops = {}
            for op, num in value.items():
                if op not in RANGE_OPS or op not in ranges[col]:
                    warnings.append(f"{key}: unknown operator {op!r}; dropped")
                elif isinstance(num, bool) or not isinstance(num, (int, float)):
                    warnings.append(f"{key} {op}: not a number ({num!r}); dropped")
                else:
                    ops[op] = float(num)
            if ops:
                out[col] = ops
        elif col in enums:
            items = value if isinstance(value, list) else [value]
            keep = []
            for item in items:
                v = str(item).strip().lower()
                if v in enums[col]:
                    keep.append(v)
                else:
                    warnings.append(f"{key}: {item!r} is not a value in attribute_schema.json; dropped")
            if keep:
                out[col] = sorted(set(keep), key=keep.index)
        else:
            warnings.append(f"unknown filter {key!r}; dropped")
    return out, warnings


def filter_sql(filters: dict, include_out_of_stock: bool) -> tuple[list[str], dict]:
    """Clean filters → WHERE conditions and their parameters. Column names come only from the
    validated keys; every value is a parameter."""
    conds: list[str] = []
    params: dict = {}
    if not include_out_of_stock:
        conds.append("in_stock")
    for i, (col, value) in enumerate(sorted(filters.items())):
        if col in RANGE_COLUMNS:
            for j, (op, num) in enumerate(sorted(value.items())):
                conds.append(f"{col} {RANGE_OPS[op]} %(f{i}_{j})s")
                params[f"f{i}_{j}"] = num
        elif col == "size":
            conds.append(f"{'sizes' if include_out_of_stock else 'sizes_in_stock'} && %(f{i})s::text[]")
            params[f"f{i}"] = list(value)
        else:
            conds.append(f"(attrs ->> %(c{i})s) = ANY(%(f{i})s::text[])")
            params[f"c{i}"], params[f"f{i}"] = col, list(value)
    return conds, params


# ------------------------------------------------------------------ SQL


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


@dataclass
class Result:
    rows: list[dict]
    filtered: int | None = 0          # entries left by the hard filters (None: not counted, no filters)
    scan: str = ""                    # "exact" | "hnsw" | "sku" | "-"
    sql_ms: float = 0.0
    embed_ms: float = 0.0
    warnings: list[str] = field(default_factory=list)


def vector_literal(vec: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.8g}" for x in vec) + "]"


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


def collapse(rows: list[dict]) -> list[dict]:
    """Entries (best first) → one card per product: the best colour, plus the other matched colours. PURE."""
    cards: dict[str, dict] = {}
    for r in rows:
        card = cards.get(r["product_id"])
        if card is None:
            cards[r["product_id"]] = dict(r, matched_colours=[r["colour_name"]])
        elif r["colour_name"] not in card["matched_colours"]:
            card["matched_colours"].append(r["colour_name"])
    return list(cards.values())


# ------------------------------------------------------------------ the `query` command (wp4_index.md §8)


def format_cards(text: str, res: Result, cards: list[dict], mode: str) -> list[str]:
    """PURE. Console lines for one query."""
    left = "no filters" if res.filtered is None else f"{res.filtered:,} entries after filters"
    head = (f"\"{text}\"  ({'SKU lookup' if res.scan == 'sku' else mode}, {left}"
            + (f", {res.scan} scan" if res.scan not in ("sku", "-") else "")
            + f", SQL {res.sql_ms:.0f} ms" + (f", embed {res.embed_ms:.0f} ms" if res.embed_ms else "") + ")")
    if not cards:
        return [head, "   no results"]
    rank = lambda v: "-" if v is None else str(v)   # noqa: E731
    lines = [head, f"  {'#':>2}  {'Product':<46} {'Colour':<14} {'From':>8}  {'Sizes in stock':<22} "
                   f"{'+col':>4} {'dense':>5} {'kw':>4} {'name':>4} {'RRF':>7}"]
    for i, c in enumerate(cards, start=1):
        sizes = " ".join(c["sizes_in_stock"] or []) or "out of stock"
        colour = c["colour_name"] + (f" +{len(c['matched_colours']) - 1}" if len(c.get("matched_colours", [])) > 1 else "")
        lines.append(f"  {i:>2}  {c['name'][:46]:<46} {colour[:14]:<14} {float(c['price_inr']):>8,.0f}  "
                     f"{sizes[:22]:<22} {max(0, (c['colour_count'] or 1) - 1):>4} {rank(c['dense_rank']):>5} "
                     f"{rank(c['keyword_rank']):>4} {rank(c['name_rank']):>4} {float(c['rrf']):>7.4f}")
    return lines


def run(config: dict, conn, report, *, texts: list[str], filters_json: str | None, mode: str = "hybrid",
        limit: int = 10, include_out_of_stock: bool = False, prompt=input) -> None:
    import json
    import sys

    from src.search_index import db
    from src.search_index import embedder as emb

    live = db.live_version(conn)
    if live is None:
        raise SystemExit("no live index version: build and swap first")
    version, model, table = live
    if model != config["model"]:
        raise SystemExit(f"the live version uses {model}, config.json `model` is {config['model']}")
    report.set("Live version", f"{version} (`search.{table}`, {model})")
    schema = json.loads(open(config["attribute_schema"], encoding="utf-8").read())
    try:
        raw = json.loads(filters_json) if filters_json else {}
    except ValueError as exc:
        raise SystemExit(f"--filters is not valid JSON: {exc}")
    filters, warnings = clean_filters(raw, schema, config["entry_text"]["filter_columns"])
    for w in warnings:
        report.warn(w)
    report.set("Mode", mode + (", including out-of-stock" if include_out_of_stock else ""))
    report.set("Filters", json.dumps(filters, ensure_ascii=False) if filters else "none")
    holder: dict = {}

    def embed(text: str) -> tuple[np.ndarray, float]:
        if "e" not in holder:
            rt = config["runtime"]
            emb.wait_for_memory(rt["min_free_gb"], rt["low_memory_wait_s"], rt["low_memory_retries"])
            print(f"loading {model} …", flush=True)
            holder["e"] = emb.Embedder(model, config["models"][model], threads=rt["threads"])
        t0 = time.monotonic()
        vec = holder["e"].embed_query(text)
        return vec, (time.monotonic() - t0) * 1000

    def one(text: str) -> None:
        text = text.strip()
        if not text:
            return
        if SKU.fullmatch(text):
            res = lookup_sku(conn, text)
        else:
            vec, ms = (None, 0.0) if mode == "lexical" else embed(text)
            res = search(conn, text, vec, filters, config["retrieval"], mode=mode,
                         include_out_of_stock=include_out_of_stock)
            res.embed_ms = ms
        cards = collapse(res.rows)[:limit]
        lines = format_cards(text, res, cards, mode)
        print("\n".join(lines) + "\n", flush=True)
        report.section(f"Query: {text}", ["```"] + lines + ["```"])
        report.count(f"\"{text}\": SQL ms", round(res.sql_ms))

    if texts:
        for t in texts:
            one(t)
    elif sys.stdin.isatty():
        print("Type a search (or a 15-digit SKU); empty line or Ctrl-D quits.")
        while True:
            try:
                line = prompt("search> ")
            except EOFError:
                break
            if not line.strip():
                break
            one(line)
    else:
        raise SystemExit("give one or more queries, or run `query` in a terminal for the prompt")
