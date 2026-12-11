"""clients/odoo_readonly.py: every Odoo session is read-only."""

from __future__ import annotations

import pytest
from psycopg.conninfo import conninfo_to_dict

from src.clients import odoo_readonly


@pytest.mark.parametrize("dsn", [
    "host=10.0.0.1 port=5432 dbname=odoo user=odoo_rw password=x",
    "postgresql://odoo_rw:x@10.0.0.1:5432/odoo",
    "host=10.0.0.1 dbname=odoo user=u options='-c statement_timeout=5000'",
])
def test_read_only_option_always_added(dsn):
    params = conninfo_to_dict(odoo_readonly.read_only_conninfo(dsn))
    assert "default_transaction_read_only=on" in params["options"]
    assert params["dbname"] == "odoo"

def test_existing_options_are_kept():
    params = conninfo_to_dict(odoo_readonly.read_only_conninfo("host=h dbname=odoo options='-c statement_timeout=5000'"))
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

    conn = odoo_readonly.connect("host=h dbname=odoo user=u", connect_fn=fake_connect)
    assert "default_transaction_read_only=on" in conninfo_to_dict(seen["conninfo"])["options"]
    assert not conn.closed

def test_connect_refuses_a_writable_session():
    conn = _Conn("off")
    with pytest.raises(RuntimeError, match="not read-only"):
        odoo_readonly.connect("host=h dbname=odoo", connect_fn=lambda _: conn)
    assert conn.closed
