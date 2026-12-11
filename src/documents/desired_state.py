"""What the index should hold now (docs/specs/search_index.md §5, §6.3, D-6 "follow the shop").

``gather`` checks the inputs, reads the Saleor ``women`` channel in full (public API, no token) and Odoo
free stock (read-only session), and assembles the documents: catalogue entries without archived SKUs,
plus products and SKUs added in Odoo (``from_shop.py``). ``build``, ``shop-sync`` and ``verify`` all
compare against it. ``assemble`` and the small helpers above it are PURE.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from src.clients import odoo_readonly
from src.common.files import read_csv, sha256_file
from src.documents.entry import Entry
from src.documents.from_catalog import build_entries
from src.documents.from_shop import ShopState, shop_state, unknown_values
from src.documents.text import content_hash, embed_text, lexical_parts

logger = logging.getLogger(__name__)


MENS = re.compile(r"\bmen'?s\b|\bmens\b", re.IGNORECASE)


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

    from src.clients.saleor_public import SaleorPublic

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
    oconn = odoo_readonly.connect(os.environ["ODOO_RO_DSN"])
    try:
        stock = odoo_readonly.free_stock(oconn, config["odoo"]["women_categ_id"], config["odoo"]["warehouse_code"])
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
