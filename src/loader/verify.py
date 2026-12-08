"""Step 6 ``verify`` (phase_2.md §8). Read-only; scoped to the selection (--pilot etc.).

The outbox check reads ``prism.sync.outbox`` through the Odoo API (user decision
2026-12-08) instead of read-only SQL.
"""

from __future__ import annotations

import csv
import json
import logging
import random
from pathlib import Path

from src.loader import id_map
from src.loader.odoo_products import check_odoo_products, find_templates, read_variants, women_category
from src.loader.odoo_stock import check_stock, warehouse_location
from src.loader.saleor_media import check_media
from src.loader.saleor_products import check_products
from src.loader.saleor_read import read_women, variant_price
from src.loader.saleor_setup import check_structure, read_state
from src.loader.server_checks import CHANNELS_BASELINE, channel_counts

logger = logging.getLogger(__name__)

SPOT = "openwork-v-neck-slit-cover-up"
SAMPLE = 200


def saleor_stock(saleor, skus: list[str], warehouse_slug: str, batch: int = 50) -> dict[str, float | None]:
    """sku -> quantity in the warehouse (None: no stock row; absent: no variant)."""
    out = {}
    for i in range(0, len(skus), batch):
        part = skus[i:i + batch]
        q = "query Stock {" + " ".join(
            f"v{j}: productVariant(sku: {json.dumps(s)}) {{ stocks {{ warehouse {{ slug }} quantity }} }}"
            for j, s in enumerate(part)) + "}"
        data = saleor.execute(q)
        for j, s in enumerate(part):
            node = data[f"v{j}"]
            if node is not None:
                out[s] = next((st["quantity"] for st in node["stocks"] if st["warehouse"]["slug"] == warehouse_slug), None)
    return out


def odoo_free(odoo, location_id: int, product_ids: list[int]) -> dict[int, float]:
    free: dict[int, float] = {}
    for q in odoo.search_read("stock.quant", [("location_id", "=", location_id), ("product_id", "in", product_ids)],
                              ["product_id", "quantity", "reserved_quantity"]):
        free[q["product_id"][0]] = free.get(q["product_id"][0], 0.0) + q["quantity"] - q["reserved_quantity"]
    return free


def run(ctx) -> None:
    saleor, odoo, plan, config, report = ctx.saleor, ctx.odoo, ctx.plan, ctx.config, ctx.report
    full = len(plan.products) == len(ctx.full_plan.products)
    sal = config["saleor"]
    channel = sal["channel"]["slug"]

    # Saleor
    state = read_state(saleor, ctx.full_plan, config)
    check_structure(state, ctx.full_plan, config, report)
    women = read_women(saleor, config)
    check_products(plan, women, config, report, full=full)
    check_media(plan, women, report)

    # Odoo
    found = find_templates(odoo, plan, config)
    variants, _ = read_variants(odoo, list(found.values()))
    check_odoo_products(plan, found, variants, config, report, full=full, odoo=odoo, women=women_category(odoo, config))

    # stock
    ids = id_map.load(config["id_map"])
    location_id, _ = warehouse_location(odoo, config["odoo"]["warehouse_code"])
    check_stock(odoo, plan, ids, location_id, report)
    skus = [v.sku for v in plan.variants if ids.get(v.sku, {}).get("odoo_product_id")]
    sample = random.Random(20261208).sample(skus, min(SAMPLE, len(skus)))
    sq = saleor_stock(saleor, sample, sal["warehouse_slug"])
    oq = odoo_free(odoo, location_id, [int(ids[s]["odoo_product_id"]) for s in sample])
    bad = [s for s in sample if (sq.get(s) or 0) != oq.get(int(ids[s]["odoo_product_id"]), 0.0)]
    report.check("stock reached Saleor", not bad and len(sample) > 0,
                 f"{len(sample) - len(bad)}/{len(sample)} sampled SKUs: Saleor quantity in {sal['warehouse_slug']} = "
                 f"Odoo free quantity; differ {bad[:5]}")

    # other channels untouched
    base_path = Path(config["baseline"])
    if base_path.exists():
        base = json.loads(base_path.read_text())
        now = channel_counts(saleor, CHANNELS_BASELINE)
        diff = {k: (base["channel_counts"].get(k), v) for k, v in now.items() if base["channel_counts"].get(k) != v}
        report.check("other channels: product counts", not diff,
                     f"unchanged since {base['taken_at']}" if not diff else f"changed (baseline, now): {diff}")
        women_skus = {v.sku for v in ctx.full_plan.variants}
        rows = odoo.search_read("prism.sync.outbox", [("flow", "=", "product"), ("create_date", ">=", base["taken_at"])],
                                ["idem_key"])
        leaked = [r["idem_key"] for r in rows if r["idem_key"].split(":")[1] in women_skus]
        report.check("other channels: outbox", not leaked,
                     f"{len(rows)} product outbox rows since {base['taken_at']}; women SKUs among them {len(leaked)} {leaked[:3]}")
    else:
        report.problem(f"no baseline at {base_path} (run plan before the load)")

    # id map
    path = Path(config["id_map"])
    raw = list(csv.DictReader(open(path, encoding="utf-8"))) if path.exists() else []
    sel = {v.sku for v in plan.variants}
    rows = [r for r in raw if r["sku"] in sel]
    filled = [r for r in rows if all(r[c] for c in id_map.COLUMNS)]
    report.check("id map", len(rows) == len(sel) and len(filled) == len(rows) and len({r["sku"] for r in raw}) == len(raw),
                 f"{len(rows)}/{len(sel)} rows, every id filled in {len(filled)}, file rows {len(raw)}, SKU unique")

    # spot check
    p = ctx.full_plan.by_handle().get(SPOT)
    if p and p in plan.products:
        node = (women.get(p.product_id) or [None])[0]
        colours = {v.color for v in p.variants}
        s_ok = bool(node) and len(node["variants"]) == 3 and len(node["media"]) == 8 and \
            all(variant_price(v, channel) == 2599 for v in node["variants"])
        o = [v for v in variants if v["active"] and v["product_tmpl_id"][0] == found.get(p.product_id)]
        o_ok = len(o) == 3 and all(abs(v["lst_price"] - 2599) < 0.005 for v in o)
        report.check("spot check", s_ok and o_ok and len(colours) == 3 and {v.size for v in p.variants} == {"One Size"},
                     f"{SPOT}: colours {sorted(colours)}, sizes {sorted({v.size for v in p.variants})}; Saleor "
                     f"{len(node['variants']) if node else 0} variants, {len(node['media']) if node else 0} images, ₹2599 "
                     f"{'ok' if s_ok else 'NO'}; Odoo {len(o)} variants at ₹2599 {'ok' if o_ok else 'NO'}")
