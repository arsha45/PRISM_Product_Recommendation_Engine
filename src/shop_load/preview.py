"""``plan`` (docs/specs/shop_load.md §2.2, §2.3 step 2): read-only overview before any --apply.

Reports: catalogue facts vs ``expected``, the merge map, pilot coverage, warehouse/zone
choice, slug clashes, what each step would create/update, the D-17 state, and writes the
channel baseline (once; ``--rebaseline`` to overwrite) for the "untouched" check.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from src.shop_load.odoo.products import find_templates, read_attributes, women_category
from src.shop_load.plan.build_plan import check_expected, stats
from src.shop_load.saleor.products import diff_products
from src.shop_load.saleor.read import read_women
from src.shop_load.saleor.setup import plan_actions, read_state
from src.shop_load.server_checks import CHANNELS_BASELINE, channel_counts, saleor_warehouses, slug_owners

logger = logging.getLogger(__name__)


def run_plan(ctx) -> None:
    saleor, odoo, plan, config, report = ctx.saleor, ctx.odoo, ctx.full_plan, ctx.config, ctx.report
    sal, ocfg = config["saleor"], config["odoo"]

    # catalogue facts
    for name, ok, detail in check_expected(plan, config["expected"]):
        report.check(f"plan: {name}", ok, detail)
    s = stats(plan)
    report.count("products / variants / colourways", f"{s['products']} / {s['variants']} / {s['colourways']}")
    report.count("images (colour-matched)", f"{s['images']} ({s['colour_images']})")
    report.count("stock zeros", s["zero_stock_skus"])

    # merge map
    lines = []
    for slug, attr in plan.attributes.items():
        groups = attr.merged.groups
        lines.append(f"### `{slug}`: {sum(1 for _ in attr.merged.of)} spellings -> {len(attr.values)} values "
                     f"({len(groups)} merged groups)")
        lines.append("")
        if groups:
            lines += ["| value | spellings (rows) |", "|---|---|"]
            lines += [f"| {attr.merged.names[g]} | " + ", ".join(f"`{k}` ({n})" for k, n in sp.items()) + " |"
                      for g, sp in sorted(groups.items())]
            lines.append("")
    report.section("Merge map (§4.3): original spellings -> one value per slug", lines)

    # pilot coverage
    pilot = plan.select(config["pilot_handles"])
    report.table("Pilot products", ["handle", "type", "category", "colours", "sizes", "variants", "price", "images",
                                    "colour imgs", "prune", "empty attrs"],
                 [[p.handle, p.product_type, " > ".join(p.category_path), len(p.colour_slugs), len(p.size_slugs),
                   len(p.variants), f"{p.price_attr or 'flat'} {p.list_price}–{max(v.price for v in p.variants)}",
                   len(p.images), sum(1 for i in p.images if i.colour_slug), len(p.odoo_prune),
                   ", ".join(k for k, v in p.attrs.items() if not v) or "—"] for p in pilot.products])

    # warehouse and zone
    swh = {w["slug"]: w for w in saleor_warehouses(saleor)}
    chosen = swh.get(sal["warehouse_slug"])
    report.check("warehouse chosen", bool(chosen) and (chosen or {}).get("externalReference") == ocfg["warehouse_code"],
                 f"Saleor `{sal['warehouse_slug'] or '—'}` (externalReference "
                 f"{(chosen or {}).get('externalReference')}) <-> Odoo `{ocfg['warehouse_code'] or '—'}`; "
                 f"zone `{sal['shipping_zone'] or '—'}'")
    if not chosen:
        report.table("Warehouse candidates", ["Saleor slug", "Odoo code (externalReference)"],
                     [[w["slug"], w["externalReference"] or "— not linked —"] for w in swh.values()])

    # Saleor step 1
    state = read_state(saleor, plan, config)
    act = plan_actions(state, plan, config)
    report.section("saleor-setup: changes to shared objects", [f"- {a}" for a in act.shared] or ["None."])
    report.section("saleor-setup: new women objects", [f"- {a}" for a in act.new] or ["None."])
    for p in act.problems:
        report.problem(f"saleor-setup: {p}")

    # Saleor step 2 + slugs
    women = read_women(saleor, config)
    d = diff_products(plan, women, sal["channel"]["slug"])
    owners = slug_owners(saleor, [p.handle for p in d.create])
    clashes = {p.handle: owners[p.handle] for p in d.create if p.handle in owners and owners[p.handle] != p.product_id}
    report.count("saleor-products: create / update / unchanged", f"{len(d.create)} / {len(d.update)} / {len(d.unchanged)}")
    report.count("slug clashes (-> -w)", len(clashes))
    if clashes:
        report.table("Slug clashes", ["handle", "owner externalReference"], sorted(clashes.items()))

    # Odoo
    wid = women_category(odoo, config)
    param = odoo.get_param(ocfg["exclude_param"])
    attrs = read_attributes(odoo, plan, config)
    found = find_templates(odoo, plan, config)
    report.section("Odoo", [
        f"- D-17: `{ocfg['category_root']}` {wid or 'missing'}; `{ocfg['exclude_param']}` = {param or 'unset'} "
        f"-> {'ready' if wid and str(param) == str(wid) else 'odoo-prepare needed after the D-17 deploy'}",
        f"- attributes present: {sorted(attrs) or 'none'} (of {len(ocfg['variant_attributes']) + len(ocfg['descriptive_attributes'])})",
        f"- templates: {len(found)} exist, {len(plan.products) - len(found)} to create; "
        f"{s['odoo_pruned_combinations']} combinations to prune; "
        f"{s['price_by_size']} priced by size, {s['price_by_colour']} by colour",
        f"- stock: warehouse `{ocfg['warehouse_code'] or '—'}`, {s['variants']} SKUs, {s['zero_stock_skus']} zeros",
    ])

    # baseline
    path = Path(config["baseline"])
    if path.exists() and not ctx.args.rebaseline:
        base = json.loads(path.read_text())
        report.count("baseline", f"kept from {base['taken_at']}: {base['channel_counts']}")
    else:
        counts = channel_counts(saleor, CHANNELS_BASELINE)
        base = {"taken_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), "channel_counts": counts}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(base, indent=2) + "\n")
        report.count("baseline", f"written {base['taken_at']} UTC: {counts}")
