"""documents/from_shop.py: what the shop holds (archived, new sizes, colours, products)."""

import json

from src.documents.from_catalog import build_entries
from src.documents.from_shop import description_text, shop_state, unknown_values

ATTRS = ["material", "fit"]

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

def test_description_text_from_editorjs_and_html():
    raw = json.dumps({"blocks": [{"data": {"text": "Soft <b>woven</b> &amp; light."}},
                                 {"data": {"items": ["Machine wash", {"content": "Dry flat"}]}}]})
    assert description_text(raw) == "Soft woven & light. Machine wash Dry flat"
    assert description_text("<p>plain</p>") == "plain"
    assert description_text(None) == ""

def test_shop_state_trims_archived_and_adds_new_sizes_colours_products():
    catalog, sku_size = _catalog()
    products = [
        _product("P1", "p1", [_variant("1", "Black", "S", 999), _variant("3", "White", "S", 899),
                              _variant("4", "BLACK", "L", 1099),        # new size of a known colour
                              _variant("5", "Green", "S", 950)]),       # new colour of a catalogue product
        # p9 (Red) archived: not in the listing
        _product("P2", "odoo-tmpl-77", [_variant("6", "Blue", "M", 1500), _variant("7", "Blue", "L", 1600),
                                        {"id": "V8", "sku": "8", "attributes": [], "pricing": None}],
                 name="Blue Floral Maxi", category={"name": "Dresses"},
                 description=json.dumps({"blocks": [{"data": {"text": "Floaty."}}]}),
                 attributes=[{"attribute": {"slug": "w-material"}, "values": [{"name": "Chiffon"}]}]),
    ]
    st = shop_state(catalog, sku_size, products, ATTRS)
    by = {e.doc_id: e for e in st.entries}
    assert set(by) == {"p1--black", "p1--white", "p1--green", "odoo-tmpl-77--blue"}
    assert [e.doc_id for e in st.archived] == ["p9--red"] and st.removed_skus == ["2", "9"]
    assert by["p1--black"].codes == ["1", "4"]                               # SKU 2 is not in the listing
    assert by["p1--black"].sizes == ["s", "l"] and by["p1--black"].source == "catalog"
    green = by["p1--green"]
    assert green.source == "shop" and green.fields["tags"] == "casual" and green.fields["color"] == "Green"
    new = by["odoo-tmpl-77--blue"]
    assert new.source == "shop" and new.fields["title"] == "Blue Floral Maxi" and new.fields["product_type"] == ""
    assert new.fields["category"] == "Dresses" and new.fields["material"] == "Chiffon"
    assert new.fields["description"] == "Floaty." and new.sizes == ["m", "l"] and new.prices == {"m": 1500, "l": 1600}
    assert by["p1--black"].colour_count == 3 and new.colour_count == 1
    assert st.skipped == ["8"] and sorted(st.added_skus) == ["4", "5", "6", "7"]
    assert st.sku_size["4"] == "l" and "9" not in st.sku_size
    assert catalog[0].codes == ["1", "2"]                                    # input not mutated
    values = {"color": {"black", "white", "green"}, "material": {"cotton"}, "size": {"s", "m"}}
    assert sorted(unknown_values(st.entries, values, ["color", "material"])) == [
        ("odoo-tmpl-77--blue", "color", "blue"), ("odoo-tmpl-77--blue", "material", "chiffon"),
        ("odoo-tmpl-77--blue", "size", "l")]
