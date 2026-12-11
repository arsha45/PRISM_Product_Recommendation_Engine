"""WP4: the Odoo session is always read-only; id_map.csv is checked against the catalogue."""

from __future__ import annotations

import pytest
from psycopg.conninfo import conninfo_to_dict

from src.search_index import odoo_ro
from src.search_index.id_map_load import validate


# ----------------------------------------------------------------- read-only Odoo sessions


@pytest.mark.parametrize("dsn", [
    "host=10.0.0.1 port=5432 dbname=odoo user=odoo_rw password=x",
    "postgresql://odoo_rw:x@10.0.0.1:5432/odoo",
    "host=10.0.0.1 dbname=odoo user=u options='-c statement_timeout=5000'",
])
def test_read_only_option_always_added(dsn):
    params = conninfo_to_dict(odoo_ro.read_only_conninfo(dsn))
    assert "default_transaction_read_only=on" in params["options"]
    assert params["dbname"] == "odoo"


def test_existing_options_are_kept():
    params = conninfo_to_dict(odoo_ro.read_only_conninfo("host=h dbname=odoo options='-c statement_timeout=5000'"))
    assert "statement_timeout=5000" in params["options"]


class _Cursor:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql = sql

    def fetchone(self):
        return (self.value,)


class _Conn:
    def __init__(self, value):
        self.value, self.closed = value, False

    def cursor(self):
        return _Cursor(self.value)

    def close(self):
        self.closed = True


def test_connect_passes_read_only_dsn_and_confirms_it():
    seen = {}

    def fake_connect(conninfo):
        seen["conninfo"] = conninfo
        return _Conn("on")

    conn = odoo_ro.connect("host=h dbname=odoo user=u", connect_fn=fake_connect)
    assert "default_transaction_read_only=on" in conninfo_to_dict(seen["conninfo"])["options"]
    assert not conn.closed


def test_connect_refuses_a_writable_session():
    conn = _Conn("off")
    with pytest.raises(RuntimeError, match="not read-only"):
        odoo_ro.connect("host=h dbname=odoo", connect_fn=lambda _: conn)
    assert conn.closed


# ----------------------------------------------------------------- id_map validation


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
