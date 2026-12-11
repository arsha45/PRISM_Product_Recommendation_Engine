"""evaluation/index_checks.py: table rows vs the shop."""

from src.documents.desired_state import assemble, saleor_index
from src.documents.from_catalog import build_entries
from src.documents.from_shop import shop_state
from src.evaluation.index_checks import compare_to_shop

ATTRS = ["material", "fit"]

CONFIG = {
    "saleor": {"thumbnail_size": 512},
    "entry_text": {"template_version": 1, "embed_fields": ["title", "color", "tags"],
                   "lexical": {"A": ["title"], "B": ["color"], "C": []}, "filter_columns": ["color", "material"]},
}

def _row(sku, color, size, price=900, pid="p1"):
    return {"product_id": pid, "handle": f"h-{pid}", "sku": sku, "title": f"Top {pid}", "color": color, "size": size,
            "price_inr": str(price), "material": "Cotton", "tags": "casual"}

def _variant(sku, colour, size, price, vid=None):
    return {"id": vid or f"V{sku}", "sku": sku, "media": [], "pricing": {"price": {"gross": {"amount": price}}},
            "attributes": [{"attribute": {"slug": "w-colour"}, "values": [{"name": colour}]},
                           {"attribute": {"slug": "w-size"}, "values": [{"name": size}]}]}

def _product(pid, ext, variants, name="Top", **extra):
    return {"id": pid, "name": name, "slug": f"s-{pid}", "externalReference": ext, "media": [], "variants": variants,
            "created": "2026-12-20T00:00:00+00:00", **extra}

def _catalog():
    rows = [_row("1", "Black", "S"), _row("2", "Black", "M"), _row("3", "White", "S"), _row("9", "Red", "S", pid="p9")]
    return build_entries(rows), {r["sku"]: r["size"].lower() for r in rows}

def _docs():
    catalog, sku_size = _catalog()
    products = [_product("P1", "p1", [_variant("1", "Black", "S", 999), _variant("2", "Black", "M", 1099),
                                      _variant("3", "White", "S", 899)]),
                _product("P9", "p9", [_variant("9", "Red", "S", 900)])]
    st = shop_state(catalog, sku_size, products, ATTRS)
    variants, media = saleor_index(products)
    return {d.entry.doc_id: d for d in assemble(st.entries, st.sku_size, variants, media, {}, CONFIG, "m")}, variants, st

def _row_of(d):
    return {"content_hash": d.hash, "variant_prices": dict(d.variant_prices), "codes": list(d.entry.codes),
            "sizes": list(d.entry.sizes), "image_path": d.image_path, "saleor_product_id": d.saleor_product_id,
            "saleor_slug": d.saleor_slug, "colour_count": d.entry.colour_count, "source": d.entry.source,
            "colour_name": d.entry.colour_name, "attrs": dict(d.attrs), "variant_ids": dict(d.variant_ids),
            "name": d.name}

def test_compare_to_shop_kinds():
    docs, _, _ = _docs()
    rows = {k: _row_of(d) for k, d in docs.items()}
    assert not any(compare_to_shop(rows, docs).values())
    rows["p1--black"]["content_hash"] = "old"                         # renamed → re-embed
    rows["p1--white"]["variant_prices"] = {"s": 799}                  # price only
    rows["p1--white"]["codes"] = ["3", "x"]                           # sizes/SKUs
    rows["gone--x"] = dict(rows["p9--red"])                           # archived
    del rows["p9--red"]                                               # new
    diff = compare_to_shop(rows, docs)
    assert diff["text"] == ["p1--black"] and diff["price"] == ["p1--white"] and diff["sizes"] == ["p1--white"]
    assert diff["missing"] == ["p9--red"] and diff["extra"] == ["gone--x"] and not diff["image"]
    rows2 = {k: _row_of(d) for k, d in docs.items()}
    rows2["p1--black"]["codes"] = list(reversed(rows2["p1--black"]["codes"]))   # order alone is not a change
    rows2["p1--white"]["colour_count"] = 5
    diff2 = compare_to_shop(rows2, docs)
    assert not diff2["sizes"] and diff2["other"] == ["p1--white"]
