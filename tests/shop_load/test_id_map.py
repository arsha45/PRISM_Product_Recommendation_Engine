"""shop_load/id_map.py: upsert."""

from src.shop_load import id_map


def test_id_map_upsert(tmp_path):
    p = tmp_path / "id_map.csv"
    id_map.upsert(p, {"b": {"product_id": "1", "saleor_variant_id": "V2"}, "a": {"product_id": "1"}}, "c1")
    id_map.upsert(p, {"a": {"odoo_product_id": 7}}, "c1")
    rows = id_map.load(p)
    assert list(rows) == ["a", "b"] and rows["a"]["odoo_product_id"] == "7" and rows["a"]["product_id"] == "1"
    assert p.read_text().splitlines()[0] == ",".join(id_map.COLUMNS)
