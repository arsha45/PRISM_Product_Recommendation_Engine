"""Stock refresh (docs/specs/search_index.md §6.2): Odoo free stock → ``search.variant_stock`` → ``sizes_in_stock`` /
``in_stock`` of an index version table, in place, with no re-embedding.

Used by ``swap`` (every entry of the version about to go live), by the ``stock`` step and by
``watch`` (only the entries whose SKUs changed, in the live version). Odoo is read through a
read-only session only.
"""

from __future__ import annotations

import logging
import os
import re
import time

from src.clients import odoo_readonly

logger = logging.getLogger(__name__)


def diff_stock(current: dict[str, float], fresh: dict[str, float]) -> tuple[dict[str, float], list[str], list[str]]:
    """PURE. ``current``: indexed SKU → stored quantity; ``fresh``: Odoo SKU → free quantity.
    Returns (indexed SKU → new quantity, only where it changed; indexed SKUs missing in Odoo, set
    to 0; Odoo SKUs not in the index)."""
    changed = {s: fresh.get(s, 0.0) for s, q in current.items() if float(q) != float(fresh.get(s, 0.0))}
    missing = sorted(s for s in current if s not in fresh)
    unknown = sorted(s for s in fresh if s not in current)
    return changed, missing, unknown


def version_table(name: str) -> str:
    if not re.fullmatch(r"colourway_doc_v\d+", name):
        raise ValueError(f"bad version table {name!r}")
    return name


def recompute(conn, table: str, doc_ids: list[str] | None) -> int:
    """Recompute ``sizes_in_stock`` (in the entry's size order) and ``in_stock`` from
    ``search.variant_stock``; only rows whose values change are written. ``doc_ids=None``: all rows."""
    t = version_table(table)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(f"""
            WITH calc AS (
              SELECT d.doc_id,
                     coalesce((SELECT array_agg(u.s ORDER BY u.ord) FROM unnest(d.sizes) WITH ORDINALITY u(s, ord)
                               WHERE u.s IN (SELECT v.size FROM search.variant_stock v
                                             WHERE v.doc_id = d.doc_id AND v.quantity_free > 0)), '{{}}') AS sz
              FROM search.{t} d
              WHERE %(ids)s::text[] IS NULL OR d.doc_id = ANY(%(ids)s))
            UPDATE search.{t} d SET sizes_in_stock = c.sz, in_stock = cardinality(c.sz) > 0, updated_at = now()
            FROM calc c
            WHERE c.doc_id = d.doc_id AND (d.sizes_in_stock IS DISTINCT FROM c.sz
                                           OR d.in_stock IS DISTINCT FROM (cardinality(c.sz) > 0))""",
                    {"ids": doc_ids})
        return cur.rowcount


def refresh(config: dict, conn, report, table: str, *, only_affected: bool = False, dry_run: bool = False) -> dict:
    """Read Odoo, update changed SKUs in ``search.variant_stock``, recompute ``sizes_in_stock`` /
    ``in_stock`` in ``table``: every entry, or with ``only_affected`` the entries of the changed SKUs.
    ``dry_run`` reads and counts, writes nothing. Returns the counts (also written to the report)."""
    started = time.monotonic()
    oconn = odoo_readonly.connect(os.environ["ODOO_RO_DSN"])
    try:
        fresh = odoo_readonly.free_stock(oconn, config["odoo"]["women_categ_id"], config["odoo"]["warehouse_code"])
    finally:
        oconn.close()
    with conn.cursor() as cur:
        cur.execute("SELECT sku, quantity_free FROM search.variant_stock")
        current = {s: float(q) for s, q in cur.fetchall()}
    changed, missing, unknown = diff_stock(current, fresh)
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT doc_id FROM search.variant_stock WHERE sku = ANY(%s)", (list(changed),))
        affected = [d for (d,) in cur.fetchall()]
    if dry_run:
        updated = 0
    else:
        if changed:
            with conn.transaction(), conn.cursor() as cur:
                cur.executemany("UPDATE search.variant_stock SET quantity_free = %s, as_of = now() WHERE sku = %s",
                                [(q, s) for s, q in changed.items()])
        # on swap the target table may be older than variant_stock: recompute every row (cheap, ~6k)
        updated = recompute(conn, table, affected if only_affected else None) if (changed or not only_affected) else 0
    out = {"Odoo SKUs read": len(fresh), "SKUs whose free stock changed": len(changed),
           "entries with a changed SKU": len(affected),
           "indexed SKUs missing in Odoo (set to 0)": len(missing), "Odoo SKUs not in the index": len(unknown),
           f"entries updated in {table}": updated,
           "stock refresh (s)": round(time.monotonic() - started, 1)}
    for k, v in out.items():
        report.count(k, v)
    if unknown:
        report.section("Odoo SKUs not in the index (first 20; added after the last shop-sync?)",
                       [f"- `{s}`" for s in unknown[:20]])
    logger.info("stock refresh: %d changed SKUs, %d entries updated in %s", len(changed), updated, table)
    return out


def run(config: dict, conn, report, *, dry_run: bool = False) -> dict | None:
    """The ``stock`` step: refresh the live version, touching only the entries whose SKUs changed."""
    from src.vectordb import versions
    live = versions.live_version(conn)
    if live is None:
        raise SystemExit("no live index version: build and swap first")
    version, _, table = live
    report.set("Live version", f"{version} (`search.{table}`)")
    out = refresh(config, conn, report, table, only_affected=True, dry_run=dry_run)
    if out["stock refresh (s)"] >= 10:
        report.warn(f"stock refresh took {out['stock refresh (s)']} s (target < 10 s)")
    return out
