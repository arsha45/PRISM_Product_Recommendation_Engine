"""Read-only SQL against .76's Odoo database (docs/specs/search_index.md §3.4, §6.2, P-8).

The login in ``ODOO_RO_DSN`` (``odoo_rw``) has INSERT/UPDATE rights, so every session is
opened with ``default_transaction_read_only=on`` and the setting is confirmed before use:
PostgreSQL then rejects any write, whatever the code does.
"""

from __future__ import annotations

import logging

from psycopg.conninfo import conninfo_to_dict, make_conninfo

logger = logging.getLogger(__name__)

READ_ONLY_OPTION = "-c default_transaction_read_only=on"


def read_only_conninfo(dsn: str) -> str:
    """The DSN with ``default_transaction_read_only=on`` added to any existing ``options``."""
    params = conninfo_to_dict(dsn)
    existing = (params.get("options") or "").strip()
    if "default_transaction_read_only=on" not in existing:
        params["options"] = f"{existing} {READ_ONLY_OPTION}".strip()
    params.setdefault("application_name", "prism-search-index")
    params.setdefault("connect_timeout", "10")
    return make_conninfo(**params)


def connect(dsn: str, *, connect_fn=None):
    """Open a read-only Odoo connection; raise if the session is not read-only."""
    if connect_fn is None:
        import psycopg
        connect_fn = psycopg.connect
    conn = connect_fn(read_only_conninfo(dsn))
    with conn.cursor() as cur:
        cur.execute("SHOW transaction_read_only")
        value = cur.fetchone()[0]
    if value != "on":
        conn.close()
        raise RuntimeError("Odoo session is not read-only; refusing to continue")
    return conn


def women_path(cur, categ_id: int) -> str:
    """``parent_path`` of the women category, as a LIKE pattern covering its children."""
    cur.execute("SELECT parent_path FROM product_category WHERE id = %s", (categ_id,))
    row = cur.fetchone()
    if row is None:
        raise RuntimeError(f"Odoo product_category {categ_id} not found")
    return row[0] + "%"


STOCK_SQL = """
SELECT p.default_code AS sku,
       COALESCE(SUM(q.quantity - q.reserved_quantity), 0) AS quantity_free
FROM product_product p
JOIN product_template t ON t.id = p.product_tmpl_id
JOIN product_category c ON c.id = t.categ_id
LEFT JOIN stock_quant q ON q.product_id = p.id AND q.location_id IN (
     SELECT l.id FROM stock_location l JOIN stock_warehouse w ON w.id = l.warehouse_id
     WHERE l.usage = 'internal' AND w.code = %(warehouse)s)
WHERE c.parent_path LIKE %(women_path)s
  AND p.active AND COALESCE(p.default_code, '') <> ''
GROUP BY p.default_code
"""


def free_stock(conn, categ_id: int, warehouse: str) -> dict[str, float]:
    """SKU -> free quantity (quantity − reserved) in the warehouse's internal locations."""
    with conn.cursor() as cur:
        cur.execute(STOCK_SQL, {"warehouse": warehouse, "women_path": women_path(cur, categ_id)})
        return {sku: float(qty) for sku, qty in cur.fetchall()}


PRICE_SQL = """
SELECT p.default_code AS sku, t.list_price + COALESCE(SUM(v.price_extra), 0) AS price
FROM product_product p
JOIN product_template t ON t.id = p.product_tmpl_id
JOIN product_category c ON c.id = t.categ_id
LEFT JOIN product_variant_combination pvc ON pvc.product_product_id = p.id
LEFT JOIN product_template_attribute_value v ON v.id = pvc.product_template_attribute_value_id
WHERE c.parent_path LIKE %(women_path)s
  AND p.active AND COALESCE(p.default_code, '') <> ''
GROUP BY p.default_code, t.list_price
"""


def variant_prices(conn, categ_id: int) -> dict[str, float]:
    """SKU -> Odoo sales price (``list_price`` + the variant's attribute ``price_extra``), P-8."""
    with conn.cursor() as cur:
        cur.execute(PRICE_SQL, {"women_path": women_path(cur, categ_id)})
        return {sku: float(price) for sku, price in cur.fetchall()}
