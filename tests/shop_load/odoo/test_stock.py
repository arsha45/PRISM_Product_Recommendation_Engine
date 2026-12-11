"""shop_load/odoo/stock.py: stock counts to apply."""

from src.shop_load.odoo.stock import counts_to_apply


def test_counts_to_apply():
    assert counts_to_apply({1: 0, 2: 5, 3: 4}, {2: 5.0, 3: 1.0}, 72) == [
        {"product_id": 3, "location_id": 72, "inventory_quantity": 4}]
