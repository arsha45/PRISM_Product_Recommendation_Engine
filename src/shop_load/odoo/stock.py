"""Step 5 ``odoo-stock`` (docs/specs/shop_load.md §6.4): seed stock in the chosen warehouse.

Quantity per SKU from ``plan.stock_quantity`` (seed 20261208). Applied as an inventory
count (``stock.quant`` with ``inventory_quantity`` in inventory mode, then
``action_apply_inventory``), only where the current quantity differs, so a re-run changes
nothing. Pattern: prism-sync ``scripts/import_quick_grocery.py`` import_stock. The
``stock_sync`` cron and the prism-sync stock worker carry the stock to Saleor.
"""

from __future__ import annotations

import logging
import xmlrpc.client
from collections import defaultdict

from src.clients.odoo_rpc import chunks
from src.shop_load import id_map

logger = logging.getLogger(__name__)

CHUNK = 200


def warehouse_location(odoo, code: str) -> tuple[int, str]:
    rows = odoo.search_read("stock.warehouse", [("code", "=", code)], ["lot_stock_id"])
    if not rows:
        raise SystemExit(f"Odoo has no warehouse {code!r}")
    return rows[0]["lot_stock_id"][0], rows[0]["lot_stock_id"][1]


def on_hand(odoo, location_id: int, product_ids: list[int]) -> dict[int, float]:
    qty: dict[int, float] = defaultdict(float)
    for part in chunks(product_ids, 500):
        for q in odoo.search_read("stock.quant", [("location_id", "=", location_id), ("product_id", "in", part)],
                                  ["product_id", "quantity"]):
            qty[q["product_id"][0]] += q["quantity"]
    return qty


def counts_to_apply(wanted: dict[int, int], current: dict[int, float], location_id: int) -> list[dict]:
    """PURE: inventory counts for products whose quantity differs."""
    return [{"product_id": pid, "location_id": location_id, "inventory_quantity": q}
            for pid, q in sorted(wanted.items()) if abs(current.get(pid, 0.0) - q) > 1e-6]


def run(ctx) -> None:
    odoo, plan, config, report = ctx.odoo, ctx.plan, ctx.config, ctx.report
    code = config["odoo"]["warehouse_code"]
    if not code:
        raise SystemExit("odoo.warehouse_code is empty (choose it at the plan step)")
    location_id, location = warehouse_location(odoo, code)
    ids = id_map.load(config["id_map"])
    no_saleor = [v.sku for v in plan.variants if not ids.get(v.sku, {}).get("saleor_variant_id")]
    no_odoo = [v.sku for v in plan.variants if not ids.get(v.sku, {}).get("odoo_product_id")]
    report.count("SKUs without Saleor variant (saleor-products first)", len(no_saleor))
    report.count("SKUs without Odoo variant (odoo-products first)", len(no_odoo))
    wanted = {int(ids[v.sku]["odoo_product_id"]): plan.stock[v.sku] for v in plan.variants
              if v.sku not in set(no_odoo)}
    current = on_hand(odoo, location_id, list(wanted))
    todo = counts_to_apply(wanted, current, location_id)
    report.count("location", f"{code}: {location} ({location_id})")
    report.count("SKUs seeded", len(wanted))
    report.count("zero-quantity SKUs (seeded)", sum(1 for v in plan.variants if plan.stock[v.sku] == 0))
    report.count("counts to apply", len(todo))
    logger.info("stock: %d SKUs, %d counts to apply in %s", len(wanted), len(todo), location)
    if not ctx.apply:
        return
    if no_saleor or no_odoo:
        raise SystemExit(f"refusing: {len(no_saleor)} SKUs lack a Saleor variant and {len(no_odoo)} an Odoo variant "
                         f"in the id map (the stock worker would park the stock as pending)")
    context = {"inventory_mode": True}
    applied = 0
    for part in chunks(todo, CHUNK):
        quant_ids = odoo.create("stock.quant", part, context=context)
        try:
            odoo.call("stock.quant", "action_apply_inventory", quant_ids, context=context)
        except xmlrpc.client.Fault as fault:
            # returns None, which XML-RPC cannot marshal; the counts are applied by then
            if "cannot marshal None" not in fault.faultString:
                raise
        applied += len(part)
        logger.info("  applied %d/%d inventory counts", applied, len(todo))
    report.count("counts applied", applied)
    check_stock(odoo, plan, ids, location_id, report)


def check_stock(odoo, plan, ids: dict, location_id: int, report) -> None:
    """§8 Stock seeded."""
    wanted = {int(ids[v.sku]["odoo_product_id"]): plan.stock[v.sku] for v in plan.variants
              if ids.get(v.sku, {}).get("odoo_product_id")}
    current = on_hand(odoo, location_id, list(wanted))
    bad = [pid for pid, q in wanted.items() if abs(current.get(pid, 0.0) - q) > 1e-6]
    zeros = sum(1 for pid, q in wanted.items() if q == 0 and current.get(pid, 0.0) == 0)
    report.check("stock seeded", not bad and len(wanted) == len(plan.variants),
                 f"{len(wanted) - len(bad)}/{len(plan.variants)} SKUs at the seeded quantity; {zeros} zeros; wrong {len(bad)}")
