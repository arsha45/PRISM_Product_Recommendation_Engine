"""``build``: a new index version ``search.colourway_doc_v<N>`` (wp4_index.md §6.1, §9).

1. Check inputs (catalogue and schema SHA-256, ``search.id_map`` loaded).
2. Read the Saleor ``women`` channel in full (public API, no token).
3. Read Odoo free stock (read-only session) into ``search.variant_stock``.
4. Build one entry per product + colour; take embeddings from the cache, embed only the missing ones.
5. Write the version table and its indexes; record it in ``search.index_version``.
6. Run the §9 checks and the P-6 gate against the new version.

The live view is never touched: ``swap`` does that after the user's OK. Writes only to the local
``PRISM_Product_Search`` database. With ``--dry-run`` it reads everything, reports how many entries
would be embedded and writes nothing (no model is loaded).
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from src.common.csv_io import read_csv, sha256_file
from src.search_index import embedder as emb
from src.search_index import odoo_ro
from src.search_index.entries import Entry, build_entries
from src.search_index.text import content_hash, embed_text, lexical_parts

logger = logging.getLogger(__name__)

MENS = re.compile(r"\bmen'?s\b|\bmens\b", re.IGNORECASE)


# ------------------------------------------------------------------ pure helpers


@dataclass
class SaleorVariant:
    sku: str
    variant_id: str
    product_id: str            # Saleor product id
    slug: str
    name: str
    price: float | None
    media_ids: list[str] = field(default_factory=list)
    updated_at: str = ""
    external_reference: str = ""


def saleor_index(products) -> tuple[dict[str, SaleorVariant], dict[str, list[str]]]:
    """Saleor products → (SKU → variant, Saleor product id → its media ids in sort order)."""
    variants: dict[str, SaleorVariant] = {}
    media: dict[str, list[str]] = {}
    for p in products:
        media[p["id"]] = [m["id"] for m in sorted(p.get("media") or [], key=lambda m: m.get("sortOrder") or 0)]
        for v in p.get("variants") or []:
            if not v.get("sku"):
                continue
            price = ((v.get("pricing") or {}).get("price") or {}).get("gross") or {}
            variants[v["sku"]] = SaleorVariant(
                v["sku"], v["id"], p["id"], p["slug"], p["name"],
                float(price["amount"]) if price.get("amount") is not None else None,
                [m["id"] for m in v.get("media") or []], p.get("updatedAt") or "", p.get("externalReference") or "")
    return variants, media


def image_path(entry_skus: list[str], variants: dict[str, SaleorVariant], media: dict[str, list[str]],
               size: int) -> tuple[str | None, bool]:
    """First image assigned to a variant of this colour, in the product's media order; otherwise
    the product's first image. Returns (path, colour-matched)."""
    vs = [variants[s] for s in entry_skus if s in variants]
    if not vs:
        return None, False
    order = media.get(vs[0].product_id, [])
    assigned = {m for v in vs for m in v.media_ids}
    for m in order:
        if m in assigned:
            return f"/thumbnail/{m}/{size}/", True
    if assigned:                                    # assigned but not in the product list (unexpected)
        return f"/thumbnail/{sorted(assigned)[0]}/{size}/", True
    return (f"/thumbnail/{order[0]}/{size}/", False) if order else (None, False)


def attrs_of(fields: dict[str, str], filter_columns: list[str]) -> dict[str, str]:
    """Filter columns lower-cased exactly as attribute_schema.json stores them; empty ones left out."""
    return {c: (fields.get(c) or "").strip().lower() for c in filter_columns if (fields.get(c) or "").strip()}


def is_mens(title: str, product_type: str) -> bool:
    return bool(MENS.search(title or "") or MENS.search(product_type or ""))


def schema_values(schema: dict) -> dict[str, set[str]]:
    return {k: set(v["rules"]["values"]) for k, v in schema.items() if v.get("type") == "enum"}


@dataclass
class Doc:
    entry: Entry
    name: str
    saleor_product_id: str | None
    saleor_slug: str | None
    variant_ids: dict[str, str]
    variant_prices: dict[str, float]
    image_path: str | None
    image_colour_matched: bool
    sizes_in_stock: list[str]
    attrs: dict[str, str]
    text: str
    hash: str
    lex: dict[str, str]
    saleor_updated_at: str


def assemble(entries: list[Entry], sku_size: dict[str, str], variants: dict[str, SaleorVariant],
             media: dict[str, list[str]], stock: dict[str, float], config: dict, model: str) -> list[Doc]:
    """Catalogue entries + Saleor + stock → documents. PURE. The name is Saleor's (follows Odoo
    renames, D-6) and goes into the embedded and keyword text."""
    et = config["entry_text"]
    thumb = config["saleor"]["thumbnail_size"]
    docs = []
    for e in entries:
        vs = [variants.get(s) for s in e.codes]
        first = next((v for v in vs if v), None)
        name = first.name if first else e.fields["title"]
        fields = dict(e.fields, title=name)
        variant_ids, prices = {}, {}
        for sku, v in zip(e.codes, vs):
            if v is None:
                continue
            size = sku_size[sku]
            variant_ids[size] = v.variant_id
            if v.price is not None:
                prices[size] = min(v.price, prices.get(size, v.price))
        path, matched = image_path(e.codes, variants, media, thumb)
        in_stock = [sku_size[s] for s in e.codes if stock.get(s, 0) > 0]
        sizes_in_stock = [s for s in e.sizes if s in set(in_stock)]
        text = embed_text(fields, et["embed_fields"])
        docs.append(Doc(e, name, first.product_id if first else None, first.slug if first else None, variant_ids,
                        prices, path, matched, sizes_in_stock, attrs_of(e.fields, et["filter_columns"]), text,
                        content_hash(et["template_version"], model, text), lexical_parts(fields, et["lexical"]),
                        first.updated_at if first else ""))
    return docs


# ------------------------------------------------------------------ database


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


def write_stock(conn, stock: dict[str, float], sku_doc: dict[str, str], sku_size: dict[str, str]) -> int:
    """Replace ``search.variant_stock`` for the indexed SKUs (missing in Odoo → 0)."""
    now = datetime.now(timezone.utc)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM search.variant_stock")
        with cur.copy("COPY search.variant_stock (sku, doc_id, size, quantity_free, as_of) FROM STDIN") as cp:
            for sku, doc in sku_doc.items():
                cp.write_row((sku, doc, sku_size[sku], stock.get(sku, 0.0), now))
    return len(sku_doc)


def write_version(conn, table: str, docs: list[Doc], matrix: np.ndarray, model: str, schema_hash: str,
                  build_cfg: dict, dim: int) -> None:
    from pgvector.psycopg import register_vector
    from psycopg.types.json import Jsonb
    register_vector(conn)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(f"SET LOCAL maintenance_work_mem = '{build_cfg['maintenance_work_mem']}'")
        cur.execute(version_ddl(table, dim))
        cols = ("doc_id, product_id, source, saleor_product_id, saleor_slug, name, colour_name, attrs, price_inr, "
                "price_max_inr, variant_prices, rating, review_count, sizes, sizes_in_stock, in_stock, variant_ids, "
                "image_path, colour_count, codes, embed_text, lex_tsv, embedding, content_hash, embed_model, "
                "schema_hash, created_at, saleor_updated_at")
        with cur.copy(f"COPY search.{table} ({cols}) FROM STDIN") as cp:
            for d, vec in zip(docs, matrix):
                e = d.entry
                f = e.fields
                cp.write_row((
                    e.doc_id, e.product_id, "catalog", d.saleor_product_id, d.saleor_slug, d.name, e.colour_name,
                    Jsonb(d.attrs), min(d.variant_prices.values()), max(d.variant_prices.values()),
                    Jsonb(d.variant_prices), f.get("rating") or None, f.get("review_count") or None, e.sizes,
                    d.sizes_in_stock, bool(d.sizes_in_stock), Jsonb(d.variant_ids), d.image_path, e.colour_count,
                    e.codes, d.text, "", "[" + ",".join(f"{x:.8g}" for x in vec) + "]", d.hash, model,
                    schema_hash, f.get("created_at") or None, d.saleor_updated_at or None))
        cur.execute("CREATE TEMP TABLE build_lex (doc_id text PRIMARY KEY, a text, b text, c text) ON COMMIT DROP")
        with cur.copy("COPY build_lex (doc_id, a, b, c) FROM STDIN") as cp:
            for d in docs:
                cp.write_row((d.entry.doc_id, d.lex.get("A", ""), d.lex.get("B", ""), d.lex.get("C", "")))
        cur.execute(f"""UPDATE search.{table} t SET lex_tsv =
                          setweight(to_tsvector('english', coalesce(l.a, '')), 'A') ||
                          setweight(to_tsvector('english', coalesce(l.b, '')), 'B') ||
                          setweight(to_tsvector('english', coalesce(l.c, '')), 'C')
                        FROM build_lex l WHERE l.doc_id = t.doc_id""")
        for stmt in version_indexes(table, build_cfg["hnsw"]):
            cur.execute(stmt)
        cur.execute(f"ANALYZE search.{table}")


# ------------------------------------------------------------------ the step


def run(config: dict, conn, report, *, dry_run: bool = False) -> None:
    import os

    from src.search_index.model_test import _be_gentle
    from src.search_index.saleor_public import SaleorPublic

    _be_gentle()
    model = config["model"]
    if not model:
        raise SystemExit("config.json `model` is empty: pick a model first (model-test)")
    spec = config["models"][model]
    exp = config["expected"]
    report.set("Model", f"{model} (`{spec['hf_id']}`, {spec['dim']} dims)")

    # 1. inputs
    catalog_sha = sha256_file(config["catalog"])
    schema_sha = sha256_file(config["attribute_schema"])
    id_map_sha = sha256_file(config["id_map"])
    report.set("catalog.csv SHA-256", f"`{catalog_sha}`")
    report.set("id_map.csv SHA-256", f"`{id_map_sha}`")
    ok = report.check("catalog.csv SHA-256", catalog_sha == exp["catalog_sha256"], catalog_sha[:16])
    ok &= report.check("attribute_schema.json SHA-256", schema_sha == exp["schema_sha256"], schema_sha[:16])
    with conn.cursor() as cur:
        cur.execute("SELECT count(*), count(DISTINCT sku) FROM search.id_map WHERE source = 'catalog'")
        n_map, n_distinct = cur.fetchone()
    ok &= report.check("search.id_map loaded", n_map == exp["skus"] == n_distinct, f"{n_map} catalogue SKUs")
    if not ok:
        return
    rows = read_csv(config["catalog"]).to_dict("records")
    entries = build_entries(rows)
    sku_size = {r["sku"]: r["size"].strip().lower() for r in rows}
    sku_doc = {s: e.doc_id for e in entries for s in e.codes}
    schema = json.loads(Path(config["attribute_schema"]).read_text(encoding="utf-8"))

    # 2. Saleor
    t0 = time.monotonic()
    saleor = SaleorPublic(os.environ["SALEOR_GRAPHQL_URL"])
    products = list(saleor.products(config["saleor"]["channel"], config["saleor"]["page_size"]))
    variants, media = saleor_index(products)
    report.count("Saleor women products read", len(products))
    report.count("Saleor women SKUs read", len(variants))
    logger.info("Saleor: %d products, %d SKUs in %.0fs", len(products), len(variants), time.monotonic() - t0)
    shop_only = sorted({v.product_id for s, v in variants.items() if s not in sku_doc})
    missing_in_saleor = sorted(s for s in sku_doc if s not in variants)
    report.count("Saleor products not in the catalogue (left to shop-sync)", len(shop_only))
    if shop_only:
        names = {p["id"]: p["name"] for p in products}
        report.section("Saleor products not in the catalogue", [f"- {names[p]} (`{p}`)" for p in shop_only[:50]])
    report.check("catalogue SKUs found in Saleor", not missing_in_saleor,
                 f"{len(sku_doc) - len(missing_in_saleor)}/{len(sku_doc)}"
                 + (f"; missing e.g. {missing_in_saleor[:5]}" if missing_in_saleor else ""))
    with conn.cursor() as cur:
        cur.execute("SELECT sku, saleor_product_id, saleor_variant_id FROM search.id_map WHERE source = 'catalog'")
        id_rows = cur.fetchall()
    id_diff = [s for s, p, v in id_rows if s in variants and (variants[s].product_id, variants[s].variant_id) != (p, v)]
    report.count("SKUs whose Saleor ids differ from id_map (Saleor used)", len(id_diff))

    # 3. Odoo stock
    t0 = time.monotonic()
    oconn = odoo_ro.connect(os.environ["ODOO_RO_DSN"])
    try:
        stock = odoo_ro.free_stock(oconn, config["odoo"]["women_categ_id"], config["odoo"]["warehouse_code"])
    finally:
        oconn.close()
    stock_read_s = time.monotonic() - t0
    report.count("Odoo women SKUs with stock rows", len(stock))
    report.count("catalogue SKUs missing in Odoo (stock 0)", sum(1 for s in sku_doc if s not in stock))
    report.count("Odoo SKUs not in the catalogue", sum(1 for s in stock if s not in sku_doc))

    # 4. entries, hashes, cache
    docs = assemble(entries, sku_size, variants, media, stock, config, model)
    renamed = [d for d in docs if d.name != d.entry.fields["title"]]
    report.count("entries", len(docs))
    report.count("entries whose Saleor name differs from the catalogue title", len(renamed))
    if renamed:
        report.section("Renamed in Saleor (first 20)", [f"- `{d.entry.doc_id}`: \"{d.entry.fields['title']}\" → "
                                                         f"\"{d.name}\"" for d in renamed[:20]])
    hashes = [d.hash for d in docs]
    cached = emb.cached(conn, model, list(dict.fromkeys(hashes)))
    to_embed = len({h for h in hashes if h not in cached})
    report.count("entries to embed (not in cache)", to_embed)
    mens = [d for d in docs if is_mens(d.name, d.entry.fields.get("product_type", ""))]
    mens_products = sorted({(d.entry.product_id, d.name) for d in mens})
    report.count("men's products (indexed, listed below)", len(mens_products))
    report.section("Men's products in the women channel (fix in Odoo later)",
                   [f"- {n} (`{p}`)" for p, n in mens_products])
    if dry_run:
        report.section("Dry run", ["Nothing written, no model loaded. A real build would embed "
                                   f"{to_embed} entries and write a new version table."])
        return

    # 5. write
    version = next_version(conn)
    table = f"colourway_doc_v{version}"
    report.set("Version", f"{version} (`search.{table}`)")
    started = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO search.index_version (version, model, dim, template_version, schema_hash,
                         catalog_sha256, id_map_sha256, started_at, status)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'building')""",
                    (version, model, spec["dim"], config["entry_text"]["template_version"], schema_sha, catalog_sha,
                     id_map_sha, started))
    try:
        t0 = time.monotonic()
        write_stock(conn, stock, sku_doc, sku_size)
        stock_write_s = time.monotonic() - t0
        rt = config["runtime"]
        emb.wait_for_memory(min_free_gb=rt["min_free_gb"], wait_s=rt["low_memory_wait_s"],
                            retries=rt["low_memory_retries"])
        embedder = emb.Embedder(model, spec, threads=rt["threads"])
        guard = {k: rt[k] for k in ("min_free_gb", "low_memory_wait_s", "low_memory_retries")}
        matrix, new, secs = emb.embed_with_cache(conn, embedder, hashes, [d.text for d in docs], [d.name for d in docs],
                                                 chunk=rt["chunk"], batch_size=rt["batch_size"], guard=guard)
        report.count("entries embedded now", new)
        t0 = time.monotonic()
        write_version(conn, table, docs, matrix, model, schema_sha, config["build"], spec["dim"])
        report.count("version table write + indexes (s)", round(time.monotonic() - t0, 1))
        report.count("Odoo stock read + write (s)", round(stock_read_s + stock_write_s, 1))
        passed = verify(config, conn, report, table, docs, entries, variants, stock, schema, embedder, matrix,
                        stock_seconds=stock_read_s + stock_write_s)
        status = "built" if passed and report.ok else "failed checks"
        with conn.cursor() as cur:
            cur.execute("UPDATE search.index_version SET docs = %s, re_embedded = %s, finished_at = now(), status = %s "
                        "WHERE version = %s", (len(docs), new, status, version))
        report.set("Status", status)
        report.section("Next", [f"Version {version} is **not live**. `swap --version {version}` makes it live "
                                "(asks first)." if status == "built" else "Fix the problems, then build again."])
    except Exception:
        with conn.cursor() as cur:
            cur.execute("UPDATE search.index_version SET finished_at = now(), status = 'failed' WHERE version = %s",
                        (version,))
        raise


# ------------------------------------------------------------------ §9 checks and the P-6 gate


def verify(config: dict, conn, report, table: str, docs: list[Doc], entries: list[Entry],
           variants: dict[str, SaleorVariant], stock: dict[str, float], schema: dict, embedder, matrix: np.ndarray,
           *, stock_seconds: float) -> bool:
    from src.search_index.model_test import EVAL_DIR, _passes, cap_per_product, collapse, lexical_lists, rrf, score

    exp, rv, bc = config["expected"], config["retrieval"], config["build"]
    ok = True
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*), count(DISTINCT doc_id) FROM search.{table}")
        n, nd = cur.fetchone()
        ok &= report.check("9 entries", n == nd == exp["colourways"], f"{n} entries (expected {exp['colourways']})")
        cur.execute(f"SELECT c, count(*) FROM search.{table}, unnest(codes) c GROUP BY c HAVING count(*) > 1")
        dup = cur.fetchall()
        cur.execute(f"SELECT count(DISTINCT c) FROM search.{table}, unnest(codes) c")
        n_codes = cur.fetchone()[0]
        ok &= report.check("9 every SKU in exactly one entry", not dup and n_codes == exp["skus"],
                           f"{n_codes} SKUs, {len(dup)} in more than one entry")
        cur.execute(f"""SELECT count(*) FILTER (WHERE vector_dims(embedding) <> %s),
                               count(*) FILTER (WHERE lex_tsv = ''::tsvector),
                               count(*) FILTER (WHERE saleor_product_id = '' OR saleor_slug = ''),
                               count(*) FILTER (WHERE price_inr IS NULL OR price_inr <= 0),
                               count(*) FILTER (WHERE image_path IS NULL)
                        FROM search.{table}""", (config["models"][config["model"]]["dim"],))
        bad_dim, empty_lex, no_ids, no_price, no_image = cur.fetchone()
    ok &= report.check("9 completeness", not (bad_dim or empty_lex or no_ids or no_price),
                       f"wrong dim {bad_dim}, empty keyword text {empty_lex}, no Saleor ids {no_ids}, "
                       f"no price {no_price}")
    report.count("entries without an image (listed)", no_image)
    if no_image:
        report.section("Entries without an image", [f"- `{d.entry.doc_id}`" for d in docs if not d.image_path][:50])
    report.count("entries with a colour-matched image", sum(1 for d in docs if d.image_colour_matched))

    values = schema_values(schema)
    bad_vals = [(d.entry.doc_id, c, v) for d in docs for c, v in d.attrs.items() if c in values and v not in values[c]]
    bad_vals += [(d.entry.doc_id, "size", s) for d in docs for s in d.entry.sizes if s not in values.get("size", {s})]
    ok &= report.check("9 filter values in attribute_schema.json", not bad_vals,
                       f"{len(bad_vals)} unknown" + (f", e.g. {bad_vals[:3]}" if bad_vals else ""))

    bad_price = [d.entry.doc_id for d in docs
                 if min(d.variant_prices.values()) != min(variants[s].price for s in d.entry.codes if s in variants)]
    ok &= report.check("9 prices = lowest Saleor women price", not bad_price, f"{len(bad_price)} differ")
    cat_diff = sum(1 for d in docs if abs(min(d.variant_prices.values()) - d.entry.min_price) > 0.005)
    report.count("entries whose Saleor from-price differs from the catalogue", cat_diff)

    with conn.cursor() as cur:
        cur.execute(f"""WITH s AS (SELECT doc_id, array_agg(size ORDER BY size) FILTER (WHERE quantity_free > 0) AS sz
                                   FROM search.variant_stock GROUP BY doc_id)
                        SELECT count(*) FILTER (WHERE s.doc_id IS NULL),
                               count(*) FILTER (WHERE coalesce(s.sz, '{{}}') <>
                                   (SELECT coalesce(array_agg(x ORDER BY x), '{{}}') FROM unnest(t.sizes_in_stock) x)
                                   OR t.in_stock <> (cardinality(t.sizes_in_stock) > 0))
                        FROM search.{table} t LEFT JOIN s ON s.doc_id = t.doc_id""")
        no_stock_rows, disagree = cur.fetchone()
        cur.execute(f"SELECT count(*) FROM search.{table}, unnest(codes) c "
                    "WHERE c NOT IN (SELECT sku FROM search.variant_stock)")
        uncovered = cur.fetchone()[0]
        cur.execute(f"SELECT count(*) FILTER (WHERE in_stock) FROM search.{table}")
        n_in = cur.fetchone()[0]
    ok &= report.check("9 stock", not (no_stock_rows or disagree or uncovered),
                       f"SKUs without a stock row {uncovered}, entries disagreeing {disagree}; "
                       f"{n_in} entries in stock; read + write {stock_seconds:.1f} s")
    if stock_seconds >= 10:
        report.warn(f"Odoo stock read + write took {stock_seconds:.1f} s (target < 10 s for `stock`)")

    sc = bc["spot_check"]
    spot = [d for d in docs if d.entry.handle == sc["handle"]]
    spot_ok = (sorted(d.entry.colour_name.lower() for d in spot) == sorted(sc["colours"])
               and all(d.entry.sizes == sc["sizes"] for d in spot)
               and all(min(d.variant_prices.values()) == sc["price_inr"] for d in spot))
    ok &= report.check("9 spot check", spot_ok, f"`{sc['handle']}`: " + "; ".join(
        f"{d.entry.colour_name} {d.entry.sizes} ₹{min(d.variant_prices.values()):,.0f}" for d in spot))

    # query smoke + P-6 gate: the same retrieval as the model test, on the new table
    doc_product = {d.entry.doc_id: d.entry.product_id for d in docs}
    doc_ids = [d.entry.doc_id for d in docs]
    per_list, k_rrf, max_cw = rv["per_list"], rv["rrf_k"], rv["max_colourways_per_product"]

    def hybrid(text: str, allowed: set[str] | None) -> list[str]:
        sims = matrix @ embedder.embed_query(text)
        dense = [doc_ids[i] for i in np.argsort(-sims) if allowed is None or doc_ids[i] in allowed]
        dense = cap_per_product(dense, doc_product, max_cw)[:per_list]
        fts, trgm = lexical_lists(conn, text, sorted(allowed) if allowed is not None else None, per_list, table=table)
        lists = [dense] + [cap_per_product(lst, doc_product, max_cw)[:per_list] for lst in (fts, trgm) if lst]
        return [d for d, _ in rrf(lists, k_rrf)]

    sq = bc["smoke_query"]
    by_doc = {d.entry.doc_id: d for d in docs}
    top = hybrid(sq["text"], None)[:1]
    top_d = by_doc[top[0]] if top else None
    ok &= report.check("9 query smoke (text)", bool(top_d and top_d.entry.handle == sq["handle"]
                                                     and top_d.entry.colour_name.lower() == sq["colour"]),
                       f"\"{sq['text']}\" → {top_d.name} / {top_d.entry.colour_name}" if top_d else "no result")
    spot_sku = spot[0].entry.codes[0] if spot else ""
    with conn.cursor() as cur:
        cur.execute(f"SELECT product_id FROM search.{table} WHERE %s = ANY(codes)", (spot_sku,))
        hit = cur.fetchall()
    ok &= report.check("9 query smoke (SKU)", len(hit) == 1 and spot and hit[0][0] == spot[0].entry.product_id,
                       f"{spot_sku} → {len(hit)} entry")

    qspec = json.loads((EVAL_DIR / "queries.json").read_text(encoding="utf-8"))
    relevant = json.loads((EVAL_DIR / "relevant.json").read_text(encoding="utf-8"))["relevant"]
    priced = {e.doc_id: e for e in entries}
    for d in docs:                                   # filters use the Saleor prices of the index
        priced[d.entry.doc_id].prices = dict(d.variant_prices)
    recalls, ndcgs = [], []
    for q in qspec["queries"]:
        if not q.get("rule_2"):
            continue
        f = q.get("filters") or {}
        allowed = {e.doc_id for e in entries if _passes(f, e)} if f else None
        ranked = collapse(hybrid(q["text"], allowed), doc_product)
        s = score(ranked, relevant[q["id"]])
        recalls.append(s["recall50"])
        ndcgs.append(s["ndcg10"])
    gate = bc["gate"]
    r50, nd10 = sum(recalls) / len(recalls), sum(ndcgs) / len(ndcgs)
    report.count("test queries: hybrid NDCG@10 on the new version", round(nd10, 3))
    ok &= report.check("P-6 gate (Recall@50 within tolerance)", r50 >= gate["recall50_baseline"] - gate["tolerance"],
                       f"{r50:.3f} vs model test {gate['recall50_baseline']:.3f} (± {gate['tolerance']})")
    return ok
