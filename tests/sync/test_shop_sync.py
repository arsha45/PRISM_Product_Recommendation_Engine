"""sync/shop_sync.py: Odoo vs Saleor price mismatches."""

from src.documents.desired_state import assemble, saleor_index
from src.documents.from_catalog import build_entries
from src.documents.from_shop import shop_state
from src.sync.shop_sync import price_mismatches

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

def test_price_mismatches_lists_only_differences():
    docs, variants, st = _docs()
    odoo = {"1": 999.0, "2": 1000.0, "3": 899.004}
    assert price_mismatches(docs.values(), variants, st.sku_size, odoo) == [("2", "Top", "m", 1099.0, 1000.0)]
