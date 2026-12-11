"""The §9 checks (docs/specs/search_index.md §9), run against an index table: by ``build`` on the new version
(``strict``: the table must match the shop exactly) and by ``verify`` on the live version (differences
from the shop are drift that the next ``shop-sync`` fixes, so they are warnings).

The rules follow the shop (decided 2026-12-11): every SKU still in the Saleor ``women`` listing is
in exactly one entry; archived products are listed, not failures. The query smoke test and the P-6
gate run through ``query.search``, the same SQL the ``query`` command uses. Read-only.
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal

from src.embeddings import cache
from src.retrieval.cards import collapse
from src.retrieval.filters import clean_filters
from src.retrieval.hybrid_sql import RELATION
from src.retrieval.search import Result, lookup_sku, search

logger = logging.getLogger(__name__)

TABLE_COLUMNS = ["doc_id", "product_id", "source", "name", "colour_name", "attrs", "price_inr", "price_max_inr",
                 "variant_prices", "sizes", "codes", "content_hash", "image_path", "saleor_product_id", "saleor_slug",
                 "colour_count", "variant_ids"]

LABELS = {"missing": "in the shop, not in the index", "extra": "in the index, no longer in the shop",
          "text": "embedded text differs (rename, re-embed)", "price": "prices differ from Saleor",
          "sizes": "sizes or SKUs differ", "image": "image differs",
          "other": "Saleor ids, slug, colour count or filter values differ"}


def _num(v) -> float:
    return float(v) if isinstance(v, (int, float, Decimal)) else float(str(v))


def compare_to_shop(rows: dict[str, dict], docs: dict) -> dict[str, list[str]]:
    """PURE. Table rows vs the documents the shop implies → doc ids per kind of difference."""
    out: dict[str, list[str]] = {"missing": sorted(set(docs) - set(rows)), "extra": sorted(set(rows) - set(docs)),
                                 "text": [], "price": [], "sizes": [], "image": [], "other": []}
    for doc_id in sorted(set(rows) & set(docs)):
        r, d = rows[doc_id], docs[doc_id]
        if r["content_hash"] != d.hash:
            out["text"].append(doc_id)
        if {k: _num(v) for k, v in (r["variant_prices"] or {}).items()} != d.variant_prices:
            out["price"].append(doc_id)
        if sorted(r["codes"]) != sorted(d.entry.codes) or list(r["sizes"]) != d.entry.sizes:
            out["sizes"].append(doc_id)
        if r["image_path"] != d.image_path:
            out["image"].append(doc_id)
        if ((r["saleor_product_id"], r["saleor_slug"], r["colour_count"], r["source"], r["colour_name"])
                != (d.saleor_product_id, d.saleor_slug, d.entry.colour_count, d.entry.source, d.entry.colour_name)
                or (r["attrs"] or {}) != d.attrs or (r["variant_ids"] or {}) != d.variant_ids):
            out["other"].append(doc_id)
    return out


def check_index(config: dict, conn, report, relation: str, state, embedder, *, strict: bool,
                stock_seconds: float | None) -> bool:
    if not RELATION.fullmatch(relation):
        raise ValueError(f"bad relation {relation!r}")
    model = config["model"]
    dim = config["models"][model]["dim"]
    docs = {d.entry.doc_id: d for d in state.docs}
    ok = True

    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(TABLE_COLUMNS)} FROM {relation}")
        rows = {r[0]: dict(zip(TABLE_COLUMNS, r)) for r in cur.fetchall()}

    # entries and SKUs, against the shop
    diff = compare_to_shop(rows, docs)
    n_cat = sum(1 for r in rows.values() if r["source"] == "catalog")
    report.count("index entries (catalogue / shop)", f"{len(rows)} ({n_cat} / {len(rows) - n_cat})")
    labels = LABELS
    drift = {k: v for k, v in diff.items() if v}
    detail = "; ".join(f"{len(v)} {labels[k]}" for k, v in drift.items()) or "none"
    if strict:
        ok &= report.check("9 entries match the shop", not drift, detail)
    else:
        report.count("entries differing from the shop (next shop-sync fixes them)", detail)
        if drift:
            report.warn(f"index differs from the shop: {detail}. `shop-sync` applies these.")
    if drift:
        report.section("Differences from the shop (first 20 per kind)",
                       [f"- {labels[k]}: " + ", ".join(f"`{d}`" for d in v[:20]) for k, v in drift.items()])
    sku_entries: dict[str, int] = {}
    for r in rows.values():
        for s in r["codes"]:
            sku_entries[s] = sku_entries.get(s, 0) + 1
    dup = [s for s, n in sku_entries.items() if n > 1]
    shop_skus = set(state.shop.sku_size)
    not_indexed = sorted(shop_skus - set(sku_entries))
    ok &= report.check("9 every shop SKU in exactly one entry", not dup and (not strict or not not_indexed),
                       f"{len(sku_entries)} SKUs indexed; {len(dup)} in more than one entry; "
                       f"{len(not_indexed)} shop SKUs not indexed; "
                       f"{len(state.shop.removed_skus)} catalogue SKUs archived (listed)")

    # completeness
    with conn.cursor() as cur:
        cur.execute(f"""SELECT count(*) FILTER (WHERE vector_dims(embedding) <> %s),
                               count(*) FILTER (WHERE lex_tsv = ''::tsvector),
                               count(*) FILTER (WHERE saleor_product_id = '' OR saleor_slug = ''),
                               count(*) FILTER (WHERE price_inr IS NULL OR price_inr <= 0),
                               count(*) FILTER (WHERE price_inr <> (SELECT min(value::numeric)
                                                                    FROM jsonb_each_text(variant_prices))),
                               count(*) FILTER (WHERE embed_model <> %s),
                               count(*) FILTER (WHERE image_path IS NULL)
                        FROM {relation}""", (dim, model))
        bad_dim, empty_lex, no_ids, no_price, price_mismatch, other_model, no_image = cur.fetchone()
    ok &= report.check("9 completeness", not (bad_dim or empty_lex or no_ids or no_price or price_mismatch or other_model),
                       f"wrong dim {bad_dim}, other model {other_model}, empty keyword text {empty_lex}, "
                       f"no Saleor ids {no_ids}, no price {no_price}, from-price ≠ lowest size price {price_mismatch}")
    report.count("entries without an image (listed)", no_image)
    if no_image:
        report.section("Entries without an image", [f"- `{d}`" for d, r in rows.items() if not r["image_path"]][:50])

    # filter values (catalogue entries; shop entries are listed by gather)
    from src.documents.desired_state import schema_values
    values = schema_values(state.schema)
    bad_vals = [(d, c, v) for d, r in rows.items() if r["source"] == "catalog"
                for c, v in (r["attrs"] or {}).items() if c in values and v not in values[c]]
    bad_vals += [(d, "size", s) for d, r in rows.items() if r["source"] == "catalog"
                 for s in r["sizes"] if s not in values.get("size", {s})]
    ok &= report.check("9 filter values in attribute_schema.json", not bad_vals,
                       f"{len(bad_vals)} unknown in catalogue entries" + (f", e.g. {bad_vals[:3]}" if bad_vals else ""))

    # prices vs Saleor
    detail = f"{len(diff['price'])} entries differ from the Saleor women prices"
    if strict:
        ok &= report.check("9 prices = Saleor women prices", not diff["price"], detail)
    else:
        report.count("entries whose prices differ from Saleor (next shop-sync fixes them)", len(diff["price"]))
    cat_diff = sum(1 for d in state.docs if d.entry.source == "catalog"
                   and abs(min(d.variant_prices.values()) - d.entry.min_price) > 0.005)
    report.count("entries whose Saleor from-price differs from the catalogue", cat_diff)

    # stock
    with conn.cursor() as cur:
        cur.execute(f"""WITH s AS (SELECT doc_id, array_agg(size ORDER BY size) FILTER (WHERE quantity_free > 0) AS sz
                                   FROM search.variant_stock GROUP BY doc_id)
                        SELECT count(*) FILTER (WHERE coalesce(s.sz, '{{}}') <>
                                   (SELECT coalesce(array_agg(x ORDER BY x), '{{}}') FROM unnest(t.sizes_in_stock) x)
                                   OR t.in_stock <> (cardinality(t.sizes_in_stock) > 0)),
                               count(*) FILTER (WHERE t.in_stock)
                        FROM {relation} t LEFT JOIN s ON s.doc_id = t.doc_id""")
        disagree, n_in = cur.fetchone()
        cur.execute(f"SELECT count(*) FROM {relation}, unnest(codes) c "
                    "WHERE c NOT IN (SELECT sku FROM search.variant_stock)")
        uncovered = cur.fetchone()[0]
    timing = f"; Odoo stock read {stock_seconds:.1f} s" if stock_seconds is not None else ""
    ok &= report.check("9 stock", not (disagree or uncovered),
                       f"SKUs without a stock row {uncovered}, entries disagreeing {disagree}; {n_in} entries in stock"
                       + timing)
    if stock_seconds is not None and stock_seconds >= 10:
        report.warn(f"Odoo stock took {stock_seconds:.1f} s (target < 10 s for `stock`)")

    # re-run: what a second build with the same inputs would embed
    hashes = list(dict.fromkeys(d.hash for d in state.docs))
    missing = len(hashes) - len(cache.cached(conn, model, hashes))
    ok &= report.check("9 re-run embeds 0", missing == 0, f"{missing} entries not in the embedding cache")

    # spot check
    sc = config["build"]["spot_check"]
    pids = {e.product_id for e in state.catalog if e.handle == sc["handle"]}
    spot = [r for r in rows.values() if r["product_id"] in pids]
    spot_ok = (sorted(r["colour_name"].lower() for r in spot) == sorted(sc["colours"])
               and all(list(r["sizes"]) == sc["sizes"] for r in spot)
               and all(_num(r["price_inr"]) == sc["price_inr"] for r in spot))
    ok &= report.check("9 spot check", spot_ok, f"`{sc['handle']}`: " + "; ".join(
        f"{r['colour_name']} {list(r['sizes'])} ₹{_num(r['price_inr']):,.0f}" for r in spot))

    # query smoke (text and SKU), through the query path
    rv = config["retrieval"]
    sq = config["build"]["smoke_query"]
    smoke = search(conn, sq["text"], embedder.embed_query(sq["text"]), {}, rv, relation=relation)
    top = smoke.rows[0] if smoke.rows else None
    top_pid = {e.product_id for e in state.catalog if e.handle == sq["handle"]}
    ok &= report.check("9 query smoke (text)", bool(top and top["product_id"] in top_pid
                                                     and top["colour_name"].lower() == sq["colour"]),
                       f"\"{sq['text']}\" → {top['name']} / {top['colour_name']} ({smoke.sql_ms:.0f} ms SQL)"
                       if top else "no result")
    spot_sku = spot[0]["codes"][0] if spot else ""
    hit = lookup_sku(conn, spot_sku, relation) if spot_sku else Result([])
    ok &= report.check("9 query smoke (SKU)", len(hit.rows) == 1 and hit.rows[0]["product_id"] in pids,
                       f"{spot_sku} → {len(hit.rows)} entry")

    ok &= p6_gate(config, conn, report, relation, embedder)
    return ok


def p6_gate(config: dict, conn, report, relation: str, embedder) -> bool:
    """Hybrid Recall@50 on the scored test queries, through ``query.search``, within tolerance of the
    model-test result (P-6). Stock is ignored, as in the model test."""
    from src.evaluation.metrics import score
    from src.evaluation.seed_queries import SEED_DIR

    qspec = json.loads((SEED_DIR / "queries.json").read_text(encoding="utf-8"))
    relevant = json.loads((SEED_DIR / "relevant.json").read_text(encoding="utf-8"))["relevant"]
    schema = json.loads(open(config["attribute_schema"], encoding="utf-8").read())
    fcols = config["entry_text"]["filter_columns"]
    recalls, ndcgs, ms = [], [], []
    for item in qspec["queries"]:
        if not item.get("rule_2"):
            continue
        filters, _ = clean_filters(item.get("filters") or {}, schema, fcols)
        res = search(conn, item["text"], embedder.embed_query(item["text"]), filters, config["retrieval"],
                       relation=relation, include_out_of_stock=True)
        ranked = [c["product_id"] for c in collapse(res.rows)]
        s = score(ranked, relevant[item["id"]])
        recalls.append(s["recall50"])
        ndcgs.append(s["ndcg10"])
        ms.append(res.sql_ms)
    gate = config["build"]["gate"]
    r50, nd10 = sum(recalls) / len(recalls), sum(ndcgs) / len(ndcgs)
    ms.sort()
    report.count("test queries: hybrid NDCG@10", round(nd10, 3))
    report.count("test queries: SQL time p50 / p95 (ms)", f"{ms[len(ms) // 2]:.0f} / {ms[int(0.95 * (len(ms) - 1))]:.0f}")
    return report.check("P-6 gate (Recall@50 within tolerance)", r50 >= gate["recall50_baseline"] - gate["tolerance"],
                        f"{r50:.3f} vs model test {gate['recall50_baseline']:.3f} (± {gate['tolerance']})")
