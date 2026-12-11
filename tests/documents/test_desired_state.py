"""documents/desired_state.py: Saleor index, images, assemble (PURE parts)."""

from src.documents.desired_state import SaleorVariant, assemble, attrs_of, image_path, is_mens, saleor_index
from src.documents.from_catalog import build_entries

CONFIG = {
    "saleor": {"thumbnail_size": 512},
    "entry_text": {"template_version": 1, "embed_fields": ["title", "color", "tags"],
                   "lexical": {"A": ["title"], "B": ["color"], "C": []}, "filter_columns": ["color", "material"]},
}

def _row(sku, color, size, price, title="Knit Top"):
    return {"product_id": "p1", "handle": "knit-top", "sku": sku, "title": title, "color": color, "size": size,
            "price_inr": str(price), "material": "Cotton, Spandex", "tags": "casual"}

def _products():
    return [{"id": "P", "name": "Knit Top Renamed", "slug": "knit-top", "updatedAt": "2026-12-08T00:00:00+00:00",
             "media": [{"id": "M2", "sortOrder": 1}, {"id": "M1", "sortOrder": 0}, {"id": "M3", "sortOrder": 2}],
             "variants": [
                 {"id": "V1", "sku": "1", "media": [{"id": "M3"}], "pricing": {"price": {"gross": {"amount": 999.0}}}},
                 {"id": "V2", "sku": "2", "media": [], "pricing": {"price": {"gross": {"amount": 1099.0}}}},
                 {"id": "V3", "sku": "3", "media": [], "pricing": {"price": {"gross": {"amount": 899.0}}}}]}]

def test_saleor_index_orders_media_and_reads_prices():
    variants, media = saleor_index(_products())
    assert media["P"] == ["M1", "M2", "M3"]
    assert variants["2"].price == 1099.0 and variants["1"].media_ids == ["M3"]

def test_image_prefers_colour_matched_then_product_first():
    variants, media = saleor_index(_products())
    assert image_path(["1"], variants, media, 512) == ("/thumbnail/M3/512/", True)
    assert image_path(["3"], variants, media, 512) == ("/thumbnail/M1/512/", False)
    assert image_path(["missing"], variants, media, 512) == (None, False)

def test_assemble_uses_saleor_name_prices_and_stock():
    rows = [_row("1", "Black", "S", 900), _row("2", "Black", "M", 1000), _row("3", "White", "S", 900)]
    entries = build_entries(rows)
    variants, media = saleor_index(_products())
    sku_size = {r["sku"]: r["size"].lower() for r in rows}
    docs = assemble(entries, sku_size, variants, media, {"1": 0, "2": 3}, CONFIG, "m")
    black = docs[0]
    assert black.name == "Knit Top Renamed" and black.text.startswith("Knit Top Renamed")
    assert black.variant_prices == {"s": 999.0, "m": 1099.0}
    assert black.variant_ids == {"s": "V1", "m": "V2"}
    assert black.sizes_in_stock == ["m"]
    assert black.attrs == {"color": "black", "material": "cotton, spandex"}
    assert docs[1].sizes_in_stock == []                      # SKU 3 missing in Odoo → 0
    assert black.hash != docs[1].hash

def test_attrs_and_mens():
    assert attrs_of({"color": " Black  White ", "material": ""}, ["color", "material"]) == {"color": "black  white"}
    assert is_mens("Men's Cargo Straight Pants", "pants")
    assert is_mens("Cargo Pants", "Mens Pants")
    assert not is_mens("Women's Cargo Pants", "pants")
    assert not is_mens("Mesh Top", "top")

def test_saleor_variant_without_price():
    variants, _ = saleor_index([{"id": "P", "name": "n", "slug": "s", "media": [],
                                 "variants": [{"id": "V", "sku": "9", "media": [], "pricing": None}]}])
    assert isinstance(variants["9"], SaleorVariant) and variants["9"].price is None
