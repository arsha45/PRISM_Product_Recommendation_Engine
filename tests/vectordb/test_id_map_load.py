"""vectordb/id_map_load.py: id_map.csv validation."""

from __future__ import annotations

from src.vectordb.id_map_load import validate


def _row(sku, pid, colour):
    return {"sku": sku, "product_id": pid, "colourway_key": f"{pid}--{colour.lower()}",
            "saleor_product_id": "P", "saleor_variant_id": "V", "saleor_slug": "s"}

CATALOG = {"1": ("p1", "Black"), "2": ("p1", "White"), "3": ("p2", "Light Blue")}

def test_valid_map_has_no_problems():
    rows = [_row("1", "p1", "Black"), _row("2", "p1", "White"), _row("3", "p2", "Light Blue")]
    assert validate(rows, CATALOG, 3) == []

def test_problems_are_reported():
    rows = [_row("1", "p1", "Black"), _row("1", "p1", "Black"), _row("2", "p1", "Beige"),
            _row("9", "p9", "Red") | {"saleor_slug": ""}]
    problems = " | ".join(validate(rows, CATALOG, 3))
    assert "duplicate" in problems
    assert "4 rows, expected 3" in problems
    assert "empty required column" in problems
    assert "not in id_map.csv" in problems          # SKU 3 missing
    assert "not in the catalogue" in problems       # SKU 9 extra
    assert "differs from the catalogue" in problems  # SKU 2 colour
