"""``odoo-prepare`` and step 4 ``odoo-products`` (docs/specs/shop_load.md §6.1–6.3, §6.5).

odoo-prepare (user decision 2026-12-08, after the D-17 deploy + Odoo restart): create
``All / Women`` and set ``prism_sync.product_sync.exclude_categ_id`` to its id.

odoo-products: attributes ``W *`` and values (same names as Saleor), the category tree,
one template per product (external id ``prism_women.tmpl_<product_id>``), pruning of
combinations not in the catalogue, ``default_code`` = SKU, per-variant prices via
``price_extra``. Refuses ``--apply`` unless the parameter equals the All / Women id and
``--d17-confirmed`` is given.
"""

from __future__ import annotations

import logging
import xmlrpc.client
from collections import defaultdict

from src.clients.odoo_rpc import chunks
from src.shop_load import id_map
from src.shop_load.plan.model import COLOR, SIZE, Plan, Product

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ categories / param


def women_category(odoo, config: dict) -> int | None:
    rows = odoo.search_read("product.category", [("complete_name", "=", config["odoo"]["category_root"])], ["id"])
    return rows[0]["id"] if rows else None


def run_prepare(ctx) -> None:
    odoo, config, report = ctx.odoo, ctx.config, ctx.report
    cfg = config["odoo"]
    parent_name, _, name = cfg["category_root"].rpartition(" / ")
    women = women_category(odoo, config)
    param = odoo.get_param(cfg["exclude_param"])
    report.section("State", [f"- `{cfg['category_root']}`: {women or 'missing'}",
                             f"- `{cfg['exclude_param']}`: {param or 'unset'}"])
    todo = []
    if women is None:
        todo.append(f"create category `{cfg['category_root']}`")
    if women is None or str(param) != str(women):
        todo.append(f"set `{cfg['exclude_param']}` to the id of `{cfg['category_root']}`")
    report.section("Changes", [f"- {t}" for t in todo] or ["None."])
    report.count("changes", len(todo))
    if not ctx.apply or not todo:
        return
    if not ctx.args.d17_confirmed:
        raise SystemExit("refusing: pass --d17-confirmed once the D-17 patch is deployed and Odoo restarted")
    if women is None:
        parent = odoo.search_read("product.category", [("complete_name", "=", parent_name)], ["id"])
        if not parent:
            raise SystemExit(f"Odoo category {parent_name!r} not found")
        women = odoo.create("product.category", {"name": name, "parent_id": parent[0]["id"]})
        logger.info("created %s (%d)", cfg["category_root"], women)
    odoo.call("ir.config_parameter", "set_param", cfg["exclude_param"], str(women))
    got = odoo.get_param(cfg["exclude_param"])
    report.check("D-17 parameter", str(got) == str(women), f"{cfg['exclude_param']} = {got} (All / Women = {women})")


# ------------------------------------------------------------------ attributes


def attribute_specs(plan: Plan, config: dict) -> list[tuple[str, str, str]]:
    """(odoo attribute name, create_variant, plan attribute slug)."""
    col_to_slug = {a.column: s for s, a in plan.attributes.items()}
    cfg = config["odoo"]
    return ([(n, "always", col_to_slug[c]) for c, n in cfg["variant_attributes"].items()] +
            [(n, "no_variant", col_to_slug[c]) for c, n in cfg["descriptive_attributes"].items()])


def read_attributes(odoo, plan: Plan, config: dict) -> dict[str, dict]:
    """odoo name -> {id, create_variant, values: {name: id}}."""
    names = [n for n, _, _ in attribute_specs(plan, config)]
    out = {}
    for a in odoo.search_read("product.attribute", [("name", "in", names)], ["name", "create_variant"]):
        out[a["name"]] = {"id": a["id"], "create_variant": a["create_variant"], "values": {}}
    if out:
        by_id = {v["id"]: k for k, v in out.items()}
        for v in odoo.search_read("product.attribute.value", [("attribute_id", "in", list(by_id))],
                                  ["name", "attribute_id"]):
            out[by_id[v["attribute_id"][0]]]["values"][v["name"]] = v["id"]
    return out


def ensure_attributes(odoo, plan: Plan, config: dict, apply: bool, report) -> dict[str, dict]:
    have = read_attributes(odoo, plan, config)
    for name, mode, slug in attribute_specs(plan, config):
        a = have.get(name)
        values = [n for _, n in plan.attributes[slug].values]
        if a and a["create_variant"] != mode:
            report.problem(f"Odoo attribute {name!r} has create_variant={a['create_variant']}, expected {mode}")
        missing = [n for n in values if not a or n not in a["values"]]
        if not a:
            report.count(f"attribute {name}", f"create with {len(values)} values")
        elif missing:
            report.count(f"attribute {name}", f"add {len(missing)} values")
        if not apply or not missing:
            continue
        if not a:
            aid = odoo.create("product.attribute", {"name": name, "create_variant": mode, "display_type": "radio"})
            a = have[name] = {"id": aid, "create_variant": mode, "values": {}}
        order = {n: i for i, n in enumerate(values)}
        for part in chunks(missing, 200):
            ids = odoo.create("product.attribute.value", [
                {"attribute_id": a["id"], "name": n, "sequence": order[n]} for n in part])
            a["values"].update(dict(zip(part, ids)))
        logger.info("Odoo attribute %s: %d values created", name, len(missing))
    return have


# ------------------------------------------------------------------ categories


def ensure_categories(odoo, plan: Plan, config: dict, women_id: int, apply: bool) -> tuple[dict, int]:
    """category path (below root) -> id; returns (ids, missing count)."""
    root = config["odoo"]["category_root"]
    existing = {c["complete_name"]: c["id"] for c in odoo.search_read(
        "product.category", [("id", "child_of", women_id)], ["complete_name"])}
    ids: dict[tuple, int] = {(): women_id}
    missing = 0
    for c in plan.categories:
        full = " / ".join((root,) + c.path)
        if full in existing:
            ids[c.path] = existing[full]
            continue
        missing += 1
        if apply:
            ids[c.path] = odoo.create("product.category", {"name": c.name, "parent_id": ids[c.path[:-1]]})
    return ids, missing


# ------------------------------------------------------------------ templates


def xmlid(p: Product) -> str:
    return f"tmpl_{p.product_id}"


def template_values(p: Product, plan: Plan, config: dict, attrs: dict, categ_ids: dict) -> dict:
    lines = []
    for name, mode, slug in attribute_specs(plan, config):
        attr = plan.attributes[slug]
        a = attrs[name]
        if attr.kind == "variant":
            key = "colour_slugs" if attr.column == COLOR else "size_slugs"
            vids = [a["values"][attr.merged.names[s]] for s in getattr(p, key)]
        else:
            v = p.attrs.get(slug)
            if not v:
                continue
            vids = [a["values"][attr.merged.names[v]]]
        lines.append((0, 0, {"attribute_id": a["id"], "value_ids": [(6, 0, vids)]}))
    return {"name": p.title, "categ_id": categ_ids[p.category_path], "list_price": float(p.list_price),
            "description_sale": p.description, "detailed_type": "product", "sale_ok": True,
            "attribute_line_ids": lines}


def find_templates(odoo, plan: Plan, config: dict) -> dict[str, int]:
    """product_id -> template id, from external ids."""
    module = config["odoo"]["external_id_module"]
    names = [xmlid(p) for p in plan.products]
    found = {}
    for part in chunks(names, 500):
        for r in odoo.search_read("ir.model.data", [("module", "=", module), ("model", "=", "product.template"),
                                                    ("name", "in", part)], ["name", "res_id"]):
            found[r["name"][len("tmpl_"):]] = r["res_id"]
    return found


def orphan_templates(odoo, women_id: int, known_ids: set[int], module: str) -> list[dict]:
    """Templates under All / Women without our external id (e.g. a crash between create and xmlid)."""
    rows = odoo.search_read("product.template", [("categ_id", "child_of", women_id)], ["name"], active_test=False)
    if not rows:
        return []
    with_xmlid = {r["res_id"] for r in odoo.search_read("ir.model.data", [
        ("module", "=", module), ("model", "=", "product.template"), ("res_id", "in", [r["id"] for r in rows])], ["res_id"])}
    return [r for r in rows if r["id"] not in with_xmlid and r["id"] not in known_ids]


# ------------------------------------------------------------------ variants


def read_variants(odoo, tmpl_ids: list[int]) -> tuple[list[dict], dict[int, dict]]:
    variants, ptavs = [], {}
    for part in chunks(tmpl_ids, 200):
        variants += odoo.search_read("product.product", [("product_tmpl_id", "in", part)],
                                     ["product_tmpl_id", "product_template_attribute_value_ids", "default_code",
                                      "active", "lst_price"], active_test=False)
        for r in odoo.search_read("product.template.attribute.value", [("product_tmpl_id", "in", part)],
                                  ["product_tmpl_id", "attribute_id", "product_attribute_value_id", "price_extra"]):
            ptavs[r["id"]] = r
    return variants, ptavs


def variant_plan(p: Product, tmpl_variants: list[dict], ptavs: dict[int, dict], plan: Plan, config: dict,
                 attrs: dict) -> tuple[list[int], dict[int, str], list[int]]:
    """PURE: (variant ids to prune, variant id -> SKU, catalogue combos with no active variant)."""
    cname, sname = config["odoo"]["variant_attributes"][COLOR], config["odoo"]["variant_attributes"][SIZE]
    cattr, sattr = plan.attributes["w-colour"], plan.attributes["w-size"]
    vname = {vid: name for a in (attrs[cname], attrs[sname]) for name, vid in a["values"].items()}
    aid = {attrs[cname]["id"]: cname, attrs[sname]["id"]: sname}
    want = {(cattr.merged.names[v.colour_slug], sattr.merged.names[v.size_slug]): v.sku for v in p.variants}
    prune, sku_of, seen = [], {}, set()
    for var in tmpl_variants:
        combo = {aid.get(ptavs[i]["attribute_id"][0]): vname.get(ptavs[i]["product_attribute_value_id"][0])
                 for i in var["product_template_attribute_value_ids"] if i in ptavs}
        key = (combo.get(cname), combo.get(sname))
        if key in want and var["active"]:
            sku_of[var["id"]] = want[key]
            seen.add(key)
        elif var["active"]:
            prune.append(var["id"])
    return prune, sku_of, [want[k] for k in want if k not in seen]


def price_writes(p: Product, tmpl_ptavs: list[dict], plan: Plan, config: dict, attrs: dict) -> dict[float, list[int]]:
    """PURE: price_extra value -> PTAV ids to set (only those that differ). Values are
    matched by id (Odoo's display name is "W Colour: Silver")."""
    cname, sname = config["odoo"]["variant_attributes"][COLOR], config["odoo"]["variant_attributes"][SIZE]
    attr_id = {COLOR: attrs[cname]["id"], SIZE: attrs[sname]["id"]}
    slug_of = {}
    for kind, pslug in ((COLOR, "w-colour"), (SIZE, "w-size")):
        name_to_slug = {n: s for s, n in plan.attributes[pslug].values}
        aname = cname if kind == COLOR else sname
        slug_of[kind] = {vid: name_to_slug.get(n) for n, vid in attrs[aname]["values"].items()}
    out: dict[float, list[int]] = defaultdict(list)
    for t in tmpl_ptavs:
        aid = t["attribute_id"][0]
        if aid not in attr_id.values():
            continue
        want = 0.0
        if p.price_attr and aid == attr_id[p.price_attr]:
            slug = slug_of[p.price_attr].get(t["product_attribute_value_id"][0])
            want = float(p.price_extra.get(slug, 0))
        if abs((t["price_extra"] or 0.0) - want) > 1e-6:
            out[want].append(t["id"])
    return out


def set_default_codes(odoo, codes: dict[int, str]) -> None:
    """default_code per variant: one ``load`` call per 500 rows (``.id`` = database id);
    falls back to single writes if ``load`` reports problems."""
    items = sorted(codes.items())
    for part in chunks(items, 500):
        res = odoo.call("product.product", "load", [".id", "default_code"], [[str(i), c] for i, c in part])
        if res.get("messages") or len(res.get("ids") or []) != len(part):
            logger.warning("load reported %s; writing one by one", res.get("messages"))
            for i, c in part:
                odoo.write("product.product", [i], {"default_code": c})


# ------------------------------------------------------------------ run


def run(ctx) -> None:
    odoo, plan, config, report = ctx.odoo, ctx.plan, ctx.config, ctx.report
    cfg = config["odoo"]
    women = women_category(odoo, config)
    param = odoo.get_param(cfg["exclude_param"])
    d17_ok = women is not None and str(param) == str(women)
    report.check("D-17 parameter set", d17_ok, f"{cfg['exclude_param']} = {param or 'unset'}; "
                                               f"{cfg['category_root']} = {women or 'missing'}")
    if ctx.apply and not (d17_ok and ctx.args.d17_confirmed):
        raise SystemExit("refusing: run odoo-prepare --apply --d17-confirmed first and pass --d17-confirmed "
                         "(D-17 deployed, Odoo restarted)")
    if ctx.apply:
        ids = id_map.load(config["id_map"])
        missing = [v.sku for v in plan.variants if not ids.get(v.sku, {}).get("saleor_variant_id")]
        if missing:
            raise SystemExit(f"{len(missing)} SKUs have no Saleor variant in the id map (run saleor-products first): {missing[:3]}")

    attrs = ensure_attributes(odoo, plan, config, ctx.apply, report)
    categ_ids, missing_cats = ensure_categories(odoo, plan, config, women, ctx.apply) if women else ({}, len(plan.categories))
    report.count("Odoo categories to create", missing_cats)

    found = find_templates(odoo, plan, config)
    new = [p for p in plan.products if p.product_id not in found]
    if women:
        orphans = orphan_templates(odoo, women, set(found.values()), cfg["external_id_module"])
        if orphans:
            names = {o["name"] for o in orphans}
            report.problem(f"{len(orphans)} templates under {cfg['category_root']} have no external id "
                           f"(not touched; products with the same name skipped): {[o['name'] for o in orphans[:3]]}")
            new = [p for p in new if p.title not in names]
    report.count("templates to create", len(new))
    report.count("templates existing", len(found))
    logger.info("Odoo: %d templates to create, %d existing", len(new), len(found))

    # existing templates: plain fields only (attribute lines are left alone, §6.2.5)
    updates = []
    if found:
        tmpl = {t["id"]: t for part in chunks(list(found.values()), 200)
                for t in odoo.read("product.template", part, ["name", "categ_id", "list_price", "description_sale"])}
        for p in plan.products:
            t = tmpl.get(found.get(p.product_id))
            if not t:
                continue
            want = {"name": p.title, "list_price": float(p.list_price), "description_sale": p.description}
            diff = {k: v for k, v in want.items() if t[k] != v}
            if categ_ids.get(p.category_path) and t["categ_id"][0] != categ_ids[p.category_path]:
                diff["categ_id"] = categ_ids[p.category_path]
            if diff:
                updates.append((t["id"], diff))
    report.count("templates to update", len(updates))
    if not ctx.apply:
        report.count("combinations to prune (new templates)", sum(len(p.odoo_prune) for p in new))
        return

    created = 0
    for part in chunks(new, cfg["template_chunk"]):
        tids = odoo.create("product.template", [template_values(p, plan, config, attrs, categ_ids) for p in part])
        odoo.create("ir.model.data", [{"module": cfg["external_id_module"], "name": xmlid(p), "model": "product.template",
                                       "res_id": tid, "noupdate": True} for p, tid in zip(part, tids)])
        found.update({p.product_id: tid for p, tid in zip(part, tids)})
        created += len(part)
        logger.info("  templates created %d/%d", created, len(new))
    for tid, diff in updates:
        odoo.write("product.template", [tid], diff)
    report.count("templates created", created)
    report.count("templates updated", len(updates))

    # variants: prune, SKUs, prices
    selected = [p for p in plan.products if p.product_id in found]
    variants, ptavs = read_variants(odoo, [found[p.product_id] for p in selected])
    by_tmpl: dict[int, list[dict]] = defaultdict(list)
    for v in variants:
        by_tmpl[v["product_tmpl_id"][0]].append(v)
    ptav_by_tmpl: dict[int, list[dict]] = defaultdict(list)
    for t in ptavs.values():
        ptav_by_tmpl[t["product_tmpl_id"][0]].append(t)
    pruned = archived = 0
    codes: dict[int, str] = {}
    price_ops: dict[float, list[int]] = defaultdict(list)
    for p in selected:
        tid = found[p.product_id]
        prune, sku_of, lacking = variant_plan(p, by_tmpl[tid], ptavs, plan, config, attrs)
        if lacking:
            report.problem(f"{p.handle}: no Odoo variant for SKUs {lacking[:5]}")
        if prune:
            try:
                odoo.unlink("product.product", prune)
                pruned += len(prune)
            except xmlrpc.client.Fault as exc:
                odoo.write("product.product", prune, {"active": False})
                archived += len(prune)
                report.problem(f"{p.handle}: unlink refused ({exc.faultString.splitlines()[-1][:120]}); "
                               f"archived {len(prune)} variants")
        cur = {v["id"]: v["default_code"] for v in by_tmpl[tid]}
        codes.update({vid: sku for vid, sku in sku_of.items() if cur.get(vid) != sku})
        for extra, ids_ in price_writes(p, ptav_by_tmpl[tid], plan, config, attrs).items():
            price_ops[extra] += ids_
    if codes:
        set_default_codes(odoo, codes)
    for extra, ids_ in price_ops.items():
        for part in chunks(ids_, 500):
            odoo.write("product.template.attribute.value", part, {"price_extra": extra})
    report.count("combinations pruned (unlinked)", pruned)
    report.count("combinations archived", archived)
    report.count("default_code set", len(codes))
    report.count("price_extra values set", sum(len(v) for v in price_ops.values()))

    variants, ptavs = read_variants(odoo, [found[p.product_id] for p in selected])
    check_odoo_products(plan, found, variants, config, report, full=len(plan.products) == len(ctx.full_plan.products),
                        odoo=odoo, women=women)
    rows = {}
    by_code = {v["default_code"]: v for v in variants if v["active"] and v["default_code"]}
    for p in selected:
        for v in p.variants:
            if v.sku in by_code:
                rows[v.sku] = {"product_id": p.product_id, "odoo_template_id": found[p.product_id],
                               "odoo_product_id": by_code[v.sku]["id"]}
    n = id_map.upsert(config["id_map"], rows, config["source_commit"])
    report.count("id_map rows written / total", f"{len(rows)} / {n}")


def check_odoo_products(plan: Plan, found: dict[str, int], variants: list[dict], config: dict, report, *,
                        full: bool, odoo=None, women: int | None = None) -> None:
    """§8 Odoo counts and prices for the selected products."""
    active = [v for v in variants if v["active"]]
    by_tmpl: dict[int, int] = defaultdict(int)
    for v in active:
        by_tmpl[v["product_tmpl_id"][0]] += 1
    wrong_n = [p.handle for p in plan.products if by_tmpl.get(found.get(p.product_id), 0) != len(p.variants)]
    report.check("odoo templates", len(found) == len(plan.products),
                 f"{len(found)}/{len(plan.products)} templates with external id")
    report.check("odoo variants", not wrong_n and len(active) == len(plan.variants),
                 f"{len(active)} active variants (expected {len(plan.variants)}); templates with wrong count {wrong_n[:3]}")
    codes = [v["default_code"] for v in active]
    report.check("odoo default_code", all(codes) and len(set(codes)) == len(codes),
                 f"set on {sum(1 for c in codes if c)}/{len(codes)}, unique {len(set(codes)) == len(codes)}")
    price = {v.sku: v.price for v in plan.variants}
    bad = [v["default_code"] for v in active if v["default_code"] in price and abs(v["lst_price"] - price[v["default_code"]]) > 0.005]
    report.check("odoo prices", not bad, f"lst_price = price_inr for {len(active) - len(bad)} variants; wrong {len(bad)} {bad[:3]}")
    if full and odoo is not None and women:
        n_t = odoo.search_count("product.template", [("categ_id", "child_of", women)])
        n_v = odoo.search_count("product.product", [("product_tmpl_id.categ_id", "child_of", women)])
        report.check("odoo counts (All / Women)", n_t == config["expected"]["products"] and n_v == config["expected"]["variants"],
                     f"templates {n_t} (expected {config['expected']['products']}), active variants {n_v} "
                     f"(expected {config['expected']['variants']})")
