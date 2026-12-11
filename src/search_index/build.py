"""``build``: a new index version ``search.colourway_doc_v<N>`` (wp4_index.md §6.1, §9).

1. ``gather``: check inputs, read the Saleor ``women`` channel in full (public API, no token) and Odoo
   free stock (read-only session), and assemble what the shop holds now: catalogue entries without
   archived SKUs, plus products and SKUs added in Odoo (D-6, ``shop.py``). ``shop-sync`` and ``verify``
   use the same function.
2. Take embeddings from the cache, embed only the missing ones.
3. Write ``search.variant_stock``, the shop rows of ``search.id_map``, the version table and its
   indexes; record it in ``search.index_version``.
4. Run the §9 checks and the P-6 gate against the new version (``index_checks.py``).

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
from src.search_index.shop import ShopState, shop_state, unknown_values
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
    created: str = ""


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
                [m["id"] for m in v.get("media") or []], p.get("updatedAt") or "", p.get("externalReference") or "",
                p.get("created") or "")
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
    created_at: str = ""                       # Saleor's, used when the catalogue has none (shop entries)
    shop_skus: list[str] = field(default_factory=list)   # SKUs added in Odoo (→ search.id_map, source 'shop')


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
                        first.updated_at if first else "", first.created if first else ""))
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


# ------------------------------------------------------------------ what the shop holds now


@dataclass
class State:
    """Everything ``build``, ``shop-sync`` and ``verify`` compare against."""
    docs: list[Doc]
    catalog: list[Entry]                     # catalogue entries, untrimmed
    shop: ShopState
    variants: dict[str, SaleorVariant]
    products: list[dict]
    stock: dict[str, float]
    schema: dict
    schema_sha: str
    catalog_sha: str
    id_map_sha: str
    stock_read_s: float


def gather(config: dict, conn, report, *, model: str) -> State | None:
    """Check inputs, read Saleor (public API) and Odoo stock (read-only), and assemble the documents
    the index should hold now (D-6). Returns None, with the reason in the report, when it must stop."""
    import os

    from src.search_index.saleor_public import SaleorPublic

    exp = config["expected"]
    catalog_sha = sha256_file(config["catalog"])
    schema_sha = sha256_file(config["attribute_schema"])
    id_map_sha = sha256_file(config["id_map"])
    report.set("catalog.csv SHA-256", f"`{catalog_sha}`")
    report.set("id_map.csv SHA-256", f"`{id_map_sha}`")
    ok = report.check("catalog.csv SHA-256", catalog_sha == exp["catalog_sha256"], catalog_sha[:16])
    ok &= report.check("attribute_schema.json SHA-256", schema_sha == exp["schema_sha256"], schema_sha[:16])
    id_rows = read_csv(config["id_map"]).to_dict("records")
    ok &= report.check("id_map.csv", len(id_rows) == exp["skus"] == len({r["sku"] for r in id_rows}),
                       f"{len(id_rows)} rows, {len({r['sku'] for r in id_rows})} distinct SKUs")
    with conn.cursor() as cur:
        cur.execute("SELECT count(*), count(DISTINCT sku) FROM search.id_map WHERE source = 'catalog'")
        n_map, n_distinct = cur.fetchone()
    ok &= report.check("search.id_map loaded", n_map == exp["skus"] == n_distinct, f"{n_map} catalogue SKUs")
    if not ok:
        return None
    rows = read_csv(config["catalog"]).to_dict("records")
    catalog = build_entries(rows)
    cat_sku_size = {r["sku"]: r["size"].strip().lower() for r in rows}
    schema = json.loads(Path(config["attribute_schema"]).read_text(encoding="utf-8"))
    et = config["entry_text"]
    attr_columns = [c for c in et["filter_columns"] if c not in ("product_type", "category", "color")]

    # Saleor women channel, in full
    t0 = time.monotonic()
    saleor = SaleorPublic(os.environ["SALEOR_GRAPHQL_URL"])
    products = list(saleor.products(config["saleor"]["channel"], config["saleor"]["page_size"]))
    variants, media = saleor_index(products)
    report.count("Saleor women products read", len(products))
    report.count("Saleor women SKUs read", len(variants))
    logger.info("Saleor: %d products, %d SKUs in %.0fs", len(products), len(variants), time.monotonic() - t0)

    shop = shop_state(catalog, cat_sku_size, products, attr_columns)
    report.count("catalogue SKUs no longer in the shop (archived in Odoo)", len(shop.removed_skus))
    report.count("catalogue entries dropped (no SKU left in the shop)", len(shop.archived))
    report.count("shop SKUs not in the catalogue (added in Odoo)", len(shop.added_skus))
    share = len(shop.removed_skus) / max(1, len(cat_sku_size))
    limit = config["shop_sync"]["max_removed_share"]
    if share > limit:
        report.problem(f"{len(shop.removed_skus)} catalogue SKUs ({share:.1%}) are missing from the Saleor listing, "
                       f"more than shop_sync.max_removed_share ({limit:.0%}). Stopped without writing: check the "
                       "Saleor read before trusting it.")
        return None
    if shop.archived:
        report.section("Catalogue entries no longer in the shop (dropped)",
                       [f"- `{e.doc_id}`: {e.fields['title']} / {e.colour_name}" for e in shop.archived[:100]])
    if shop.skipped:
        report.warn(f"{len(shop.skipped)} shop SKUs have no W Colour or W Size and are not indexed, "
                    f"e.g. {shop.skipped[:5]}")
    with conn.cursor() as cur:
        cur.execute("SELECT sku, saleor_product_id, saleor_variant_id FROM search.id_map WHERE source = 'catalog'")
        id_diff = [s for s, p, v in cur.fetchall()
                   if s in variants and (variants[s].product_id, variants[s].variant_id) != (p, v)]
    report.count("SKUs whose Saleor ids differ from id_map (Saleor used)", len(id_diff))

    # Odoo free stock, read-only
    t0 = time.monotonic()
    oconn = odoo_ro.connect(os.environ["ODOO_RO_DSN"])
    try:
        stock = odoo_ro.free_stock(oconn, config["odoo"]["women_categ_id"], config["odoo"]["warehouse_code"])
    finally:
        oconn.close()
    stock_read_s = time.monotonic() - t0
    report.count("Odoo women SKUs with stock rows", len(stock))
    report.count("indexed SKUs missing in Odoo (stock 0)", sum(1 for s in shop.sku_size if s not in stock))
    report.count("Odoo SKUs not in the shop listing", sum(1 for s in stock if s not in shop.sku_size))

    docs = assemble(shop.entries, shop.sku_size, variants, media, stock, config, model)
    added = set(shop.added_skus)
    for d in docs:
        d.shop_skus = [s for s in d.entry.codes if s in added]
    unpriced = [d for d in docs if not d.variant_prices]
    if unpriced:
        report.warn(f"{len(unpriced)} entries have no Saleor price and are not indexed: "
                    + ", ".join(f"`{d.entry.doc_id}`" for d in unpriced[:10]))
        docs = [d for d in docs if d.variant_prices]
    report.count("entries", len(docs))
    shop_docs = [d for d in docs if d.entry.source == "shop"]
    report.count("entries from the shop only (source 'shop')", len(shop_docs))
    if shop_docs:
        report.section("Entries added in Odoo after the load (source 'shop', product type empty when new)",
                       [f"- `{d.entry.doc_id}`: {d.name} / {d.entry.colour_name}, sizes {', '.join(d.entry.sizes)}"
                        for d in shop_docs[:100]])
    unknown = unknown_values(shop.entries, schema_values(schema), et["filter_columns"])
    report.count("filter values of shop entries not in attribute_schema.json", len(unknown))
    if unknown:
        report.section("Shop entries: filter values not in attribute_schema.json (filters can't reach them)",
                       [f"- `{d}` {c} = \"{v}\"" for d, c, v in unknown[:100]])
    renamed = [d for d in docs if d.entry.source == "catalog" and d.name != d.entry.fields["title"]]
    report.count("entries whose Saleor name differs from the catalogue title", len(renamed))
    if renamed:
        report.section("Renamed in Saleor (first 20)", [f"- `{d.entry.doc_id}`: \"{d.entry.fields['title']}\" → "
                                                         f"\"{d.name}\"" for d in renamed[:20]])
    return State(docs, catalog, shop, variants, products, stock, schema, schema_sha, catalog_sha, id_map_sha,
                 stock_read_s)


# ------------------------------------------------------------------ the step


def run(config: dict, conn, report, *, dry_run: bool = False) -> None:
    from src.search_index.index_checks import check_index
    from src.search_index.model_test import _be_gentle

    _be_gentle()
    model = config["model"]
    if not model:
        raise SystemExit("config.json `model` is empty: pick a model first (model-test)")
    spec = config["models"][model]
    report.set("Model", f"{model} (`{spec['hf_id']}`, {spec['dim']} dims)")
    state = gather(config, conn, report, model=model)
    if state is None:
        return
    docs = state.docs

    hashes = [d.hash for d in docs]
    cached = emb.cached(conn, model, list(dict.fromkeys(hashes)))
    to_embed = len({h for h in hashes if h not in cached})
    report.count("entries to embed (not in cache)", to_embed)
    mens_products = sorted({(d.entry.product_id, d.name) for d in docs
                            if is_mens(d.name, d.entry.fields.get("product_type", ""))})
    report.count("men's products (indexed, listed below)", len(mens_products))
    report.section("Men's products in the women channel (fix in Odoo later)",
                   [f"- {n} (`{p}`)" for p, n in mens_products])
    if dry_run:
        report.section("Dry run", ["Nothing written, no model loaded. A real build would embed "
                                   f"{to_embed} entries and write a new version table."])
        return

    version = next_version(conn)
    table = f"colourway_doc_v{version}"
    report.set("Version", f"{version} (`search.{table}`)")
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO search.index_version (version, model, dim, template_version, schema_hash,
                         catalog_sha256, id_map_sha256, started_at, status)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, now(), 'building')""",
                    (version, model, spec["dim"], config["entry_text"]["template_version"], state.schema_sha,
                     state.catalog_sha, state.id_map_sha))
    try:
        t0 = time.monotonic()
        sku_doc = {s: d.entry.doc_id for d in docs for s in d.entry.codes}
        write_stock(conn, state.stock, sku_doc, state.shop.sku_size)
        report.count("shop SKUs written to search.id_map (source 'shop')", write_shop_id_map(conn, docs, state.variants))
        stock_s = state.stock_read_s + time.monotonic() - t0
        rt = config["runtime"]
        emb.wait_for_memory(min_free_gb=rt["min_free_gb"], wait_s=rt["low_memory_wait_s"],
                            retries=rt["low_memory_retries"])
        embedder = emb.Embedder(model, spec, threads=rt["threads"])
        guard = {k: rt[k] for k in ("min_free_gb", "low_memory_wait_s", "low_memory_retries")}
        matrix, new, _ = emb.embed_with_cache(conn, embedder, hashes, [d.text for d in docs], [d.name for d in docs],
                                              chunk=rt["chunk"], batch_size=rt["batch_size"], guard=guard)
        report.count("entries embedded now", new)
        t0 = time.monotonic()
        write_version(conn, table, docs, matrix, model, state.schema_sha, config["build"], spec["dim"])
        report.count("version table write + indexes (s)", round(time.monotonic() - t0, 1))
        report.count("Odoo stock read + write (s)", round(stock_s, 1))
        passed = check_index(config, conn, report, f"search.{table}", state, embedder, strict=True,
                             stock_seconds=stock_s)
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
