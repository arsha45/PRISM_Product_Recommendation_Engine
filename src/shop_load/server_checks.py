"""Server checks before loading (docs/specs/shop_load.md §9). Read-only.

Files owned by root/odoo17 (the deployed addon, odoo.conf) are read directly when
possible, else with ``sudo -n`` (works only while sudo credentials are cached); otherwise
the check is reported as MANUAL with the command to run.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import shutil
import statistics
import subprocess
from pathlib import Path

import requests

from src.common.report import ShopLoadReport
from src.shop_load.plan.model import Plan

logger = logging.getLogger(__name__)

PRODUCT_SYNC = "prism_saleor_connector/models/product_sync.py"
CHANNELS_BASELINE = ["online", "social", "outlet", "fmcg", "store-pickup"]
REQUIRED_PERMS = {"MANAGE_PRODUCTS", "MANAGE_PRODUCT_TYPES_AND_ATTRIBUTES", "MANAGE_CHANNELS", "MANAGE_SHIPPING"}


def _read_privileged(path: str) -> bytes | None:
    try:
        return Path(path).read_bytes()
    except PermissionError:
        pass
    except FileNotFoundError:
        return None
    out = subprocess.run(["sudo", "-n", "cat", path], capture_output=True)
    return out.stdout if out.returncode == 0 else None


# ------------------------------------------------------------------ Saleor reads


def channel_counts(saleor, slugs: list[str]) -> dict[str, int]:
    q = "query ChannelCounts {" + " ".join(
        f'c{i}: products(first: 1, channel: "{s}") {{ totalCount }}' for i, s in enumerate(slugs)) + "}"
    data = saleor.execute(q)
    return {s: data[f"c{i}"]["totalCount"] for i, s in enumerate(slugs)}


def slug_owners(saleor, slugs: list[str], batch: int = 50) -> dict[str, str | None]:
    """slug -> externalReference ('' if none) of the product owning it; absent if free."""
    owners: dict[str, str | None] = {}
    for i in range(0, len(slugs), batch):
        part = slugs[i:i + batch]
        q = "query SlugOwners {" + " ".join(
            f"s{j}: product(slug: {json.dumps(s)}) {{ id externalReference }}" for j, s in enumerate(part)) + "}"
        data = saleor.execute(q)
        for j, s in enumerate(part):
            if data[f"s{j}"] is not None:
                owners[s] = data[f"s{j}"]["externalReference"] or ""
    return owners


def existing_skus_saleor(saleor, skus: list[str], batch: int = 100) -> dict[str, str]:
    """sku -> product externalReference ('' if none) for SKUs already in Saleor."""
    q = """query VariantsBySku($skus: [String!], $first: Int, $after: String) {
      productVariants(filter: {sku: $skus}, first: $first, after: $after) {
        pageInfo { hasNextPage endCursor } edges { node { sku product { externalReference } } } } }"""
    found = {}
    for i in range(0, len(skus), batch):
        for n in saleor.paginate(q, {"skus": skus[i:i + batch]}, ["productVariants"]):
            found[n["sku"]] = n["product"]["externalReference"] or ""
    return found


def saleor_warehouses(saleor) -> list[dict]:
    q = """query Warehouses($first: Int, $after: String) { warehouses(first: $first, after: $after) {
      pageInfo { hasNextPage endCursor }
      edges { node { id slug name externalReference shippingZones(first: 20) { edges { node { name } } } } } } }"""
    return list(saleor.paginate(q, {}, ["warehouses"]))


def saleor_overview(saleor) -> dict:
    q = """query Overview { shop { version } app { name permissions { code } }
      channels { id slug name isActive warehouses { slug } }
      shippingZones(first: 50) { edges { node { id name countries { code } channels { slug } warehouses { slug }
        shippingMethods { id name channelListings { channel { slug } price { amount } } } } } } }"""
    return saleor.execute(q)


# ------------------------------------------------------------------ checks


def run_server_checks(plan: Plan, config: dict, saleor, odoo, report: ShopLoadReport, *, sample: int = 50) -> dict:
    srv = config["server"]
    facts: dict = {}

    # 1 + 7: image sizes (HEAD) -> disk estimate; outbound HTTPS
    urls = [i.url for p in plan.products for i in p.images]
    rnd = random.Random(1)
    sizes, failed = [], []
    for url in rnd.sample(urls, min(sample, len(urls))):
        try:
            r = requests.head(url, timeout=20, allow_redirects=True)
            if r.status_code == 200 and r.headers.get("Content-Length"):
                sizes.append(int(r.headers["Content-Length"]))
            else:
                failed.append(f"{r.status_code} {url}")
        except requests.RequestException as exc:
            failed.append(f"{type(exc).__name__} {url}")
    usage = shutil.disk_usage(srv["saleor_media_fs"])
    est = statistics.mean(sizes) * len(urls) if sizes else 0
    free_gb = usage.free / 1024 ** 3
    report.check("1 disk for images", bool(sizes) and est * 3 < usage.free,
                 f"{len(sizes)}/{sample} sampled, mean {statistics.mean(sizes)/1024:.0f} KB, max {max(sizes)/1024:.0f} KB "
                 f"-> ~{est/1024**3:.2f} GB for {len(urls)} images (+ Saleor thumbnails); free {free_gb:.0f} GB on "
                 f"{srv['saleor_media_fs']} (volume `{srv['saleor_media_volume']}`)" if sizes else "no sizes")
    report.check("7 HTTPS to cdn.shopify.com", not failed, f"{len(sizes)} HEAD 200, {len(failed)} failed {failed[:3]}")

    # 2: live product_sync.py == develop
    ref = subprocess.run(["git", "-C", srv["prism_sync_repo"], "show", f"develop:{PRODUCT_SYNC}"],
                         capture_output=True)
    live = _read_privileged(f"{srv['odoo_addons']}/{PRODUCT_SYNC}")
    if ref.returncode != 0:
        report.problem(f"cannot read develop:{PRODUCT_SYNC} from {srv['prism_sync_repo']}")
    elif live is None:
        report.check("2 live product_sync.py", False,
                     f"MANUAL: run `sudo sha256sum {srv['odoo_addons']}/{PRODUCT_SYNC}`; develop is "
                     f"{hashlib.sha256(ref.stdout).hexdigest()[:16]}")
    else:
        same = hashlib.sha256(live).digest() == hashlib.sha256(ref.stdout).digest()
        text = live.decode()
        start = text.find("domain = [")
        line = text[:start].count("\n") + 1 if start >= 0 else None
        report.check("2 live product_sync.py", same,
                     f"{'matches' if same else 'DIFFERS FROM'} develop ({hashlib.sha256(live).hexdigest()[:16]}); "
                     f"domain at L{line}-{line + 4 if line else '?'} (spec says L40-45)")
        facts["product_sync_domain_line"] = line

    # 3: Odoo settings and user rights
    conf = _read_privileged(srv["odoo_conf"])
    if conf is None:
        report.check("3 odoo.conf workers/limits", False, f"MANUAL: run `sudo grep -E 'workers|limit_time' {srv['odoo_conf']}`")
    else:
        keys = dict(re.findall(r"^\s*(workers|limit_time_real|limit_time_cpu|max_cron_threads)\s*=\s*(\S+)",
                               conf.decode(), re.M))
        report.check("3 odoo.conf workers/limits", int(keys.get("limit_time_real", 0)) >= 300,
                     ", ".join(f"{k}={v}" for k, v in sorted(keys.items())))
    variant_group = odoo.call("ir.model.data", "check_object_reference", "product", "group_product_variant")[1]
    in_group = odoo.search_count("res.groups", [("id", "=", variant_group), ("users", "in", [odoo.uid])])
    user = odoo.read("res.users", [odoo.uid], ["login", "groups_id"])[0]
    groups = {g["full_name"] for g in odoo.read("res.groups", user["groups_id"], ["full_name"])}
    need = {"Inventory / Administrator", "Technical / Manage Product Variants", "Administration / Settings"}
    report.check("3 group_product_variant", bool(in_group), "enabled for the integration user" if in_group else "NOT enabled")
    report.check("3 Odoo user rights", need <= groups,
                 f"user `{user['login']}` (uid {odoo.uid}); has {sorted(need & groups)}; missing {sorted(need - groups)}")

    # 4: warehouses and zones
    ov = saleor_overview(saleor)
    owh = odoo.search_read("stock.warehouse", [], ["code", "name", "lot_stock_id"], order="code")
    swh = saleor_warehouses(saleor)
    channels_of = {}
    for ch in ov["channels"]:
        for w in ch["warehouses"]:
            channels_of.setdefault(w["slug"], []).append(ch["slug"])
    ref_codes = {w["externalReference"]: w["slug"] for w in swh if w["externalReference"]}
    report.table("4 Odoo warehouses", ["code", "name", "stock location", "linked Saleor warehouse"],
                 [[w["code"], w["name"], w["lot_stock_id"][1], ref_codes.get(w["code"], "— none —")] for w in owh])
    report.table("4 Saleor warehouses", ["slug", "name", "externalReference", "channels", "shipping zones"],
                 [[w["slug"], w["name"], w["externalReference"] or "", ", ".join(sorted(channels_of.get(w["slug"], []))),
                   ", ".join(z["node"]["name"] for z in w["shippingZones"]["edges"])] for w in swh])
    zones = [e["node"] for e in ov["shippingZones"]["edges"]]
    report.table("4 Saleor shipping zones", ["name", "id", "countries", "channels", "warehouses", "methods (channel: price)"],
                 [[z["name"], z["id"], ",".join(c["code"] for c in z["countries"]), ", ".join(c["slug"] for c in z["channels"]),
                   len(z["warehouses"]),
                   "; ".join(f"{m['name']} ({', '.join(f'{l['channel']['slug']}: {l['price']['amount']:g}' for l in m['channelListings'])})"
                             for m in z["shippingMethods"])] for z in zones])
    facts["warehouses"] = {"odoo": [w["code"] for w in owh], "saleor": {w["slug"]: w["externalReference"] for w in swh}}

    # 5: Saleor app and API
    perms = {p["code"] for p in ov["app"]["permissions"]}
    report.check("5 Saleor app permissions", REQUIRED_PERMS <= perms,
                 f"app `{ov['app']['name']}`, Saleor {ov['shop']['version']}; missing {sorted(REQUIRED_PERMS - perms) or 'none'}")
    bulk = saleor.execute("""query BulkArgs { __type(name: "Mutation") { fields { name args { name } } } }""")
    names = {f["name"]: [a["name"] for a in f["args"]] for f in bulk["__type"]["fields"]}
    report.check("5 productBulkCreate", "productBulkCreate" in names,
                 f"args {names.get('productBulkCreate')}; the schema declares no item limit, so the pilot "
                 f"measures it (chunk {config['saleor']['product_chunk']}); upload limit: none declared, largest "
                 f"sampled image {max(sizes)/1024:.0f} KB" if sizes else "")

    # 6: stock flow
    worker = subprocess.run(["pgrep", "-f", "prism_sync.stock_worker"], capture_output=True, text=True).stdout.split()
    crons = odoo.search_read("ir.cron", [("name", "ilike", "PRISM Sync")], ["name", "active", "interval_number",
                                                                          "interval_type", "lastcall"])
    stock_cron = next((c for c in crons if "stock" in c["name"].lower()), None)
    unlinked = [w["code"] for w in owh if w["code"] not in ref_codes and w["code"] != "WH"]
    report.check("6 stock worker + cron", bool(worker) and bool(stock_cron and stock_cron["active"]),
                 f"stock_worker pids {worker or 'NONE'}; cron "
                 + (f"'{stock_cron['name']}' active={stock_cron['active']} every {stock_cron['interval_number']} "
                    f"{stock_cron['interval_type']}, last {stock_cron['lastcall']}" if stock_cron else "MISSING"))
    report.check("6 warehouse links", not unlinked,
                 f"{len(ref_codes)} Saleor warehouses carry an Odoo code; Odoo codes without a link: {unlinked or 'none'}")
    report.table("6 PRISM crons", ["name", "active", "every", "last run"],
                 [[c["name"], c["active"], f"{c['interval_number']} {c['interval_type']}", c["lastcall"]] for c in crons])

    # 8: slug and SKU clashes
    handles = [p.handle for p in plan.products]
    suffix = config["saleor"]["slug_clash_suffix"]
    owners = slug_owners(saleor, handles)
    ours = {p.handle: p.product_id for p in plan.products}
    clashes = {h: o for h, o in owners.items() if o != ours[h]}
    suffixed = slug_owners(saleor, [h + suffix for h in clashes]) if clashes else {}
    report.check("8 slug clashes", not suffixed,
                 f"{len(clashes)} of {len(handles)} handles already used by another product -> `{suffix}`; "
                 f"{len(suffixed)} of those `{suffix}` slugs also taken; {len(owners) - len(clashes)} owned by women products")
    if clashes:
        report.table("8 Handles that will get the suffix", ["handle", "owner externalReference", "new slug"],
                     [[h, o, h + suffix] for h, o in sorted(clashes.items())])
    skus = [v.sku for v in plan.variants]
    sal_skus = existing_skus_saleor(saleor, skus)
    foreign = {s: r for s, r in sal_skus.items() if r not in set(ours.values())}
    odoo_skus = set()
    for i in range(0, len(skus), 500):
        odoo_skus |= {r["default_code"] for r in odoo.search_read("product.product", [("default_code", "in", skus[i:i + 500])],
                                                                  ["default_code"], active_test=False)}
    report.check("8 SKU clashes", not foreign and not odoo_skus,
                 f"Saleor: {len(sal_skus)} catalogue SKUs exist ({len(foreign)} on non-women products); "
                 f"Odoo: {len(odoo_skus)} catalogue SKUs exist as default_code")
    facts["slug_clashes"] = sorted(clashes)

    # 9: baseline per channel
    counts = channel_counts(saleor, CHANNELS_BASELINE)
    report.table("9 Baseline products per channel", ["channel", "products"], [[k, v] for k, v in counts.items()])
    facts["channel_counts"] = counts

    # women objects already present?
    sal = config["saleor"]
    present = saleor.execute("""query Present($cats: [String!], $attrs: [String!], $types: [String!]) {
      categories(first: 100, filter: {slugs: $cats}) { totalCount }
      attributes(first: 20, filter: {slugs: $attrs}) { edges { node { slug } } }
      productTypes(first: 10, filter: {slugs: $types}) { edges { node { slug } } } }""", {
        "cats": [sal["category_root"]["slug"]] + [c.slug for c in plan.categories],
        "attrs": [a.slug for a in plan.attributes.values()],
        "types": [t["slug"] for t in sal["product_types"]]})
    women_channel = any(c["slug"] == sal["channel"]["slug"] for c in ov["channels"])
    report.section("Women objects already in Saleor/Odoo", [
        f"- Saleor channel `{sal['channel']['slug']}`: {'exists' if women_channel else 'missing'}",
        f"- Saleor categories (root + {len(plan.categories)}): {present['categories']['totalCount']} exist",
        f"- Saleor attributes w-*: {[e['node']['slug'] for e in present['attributes']['edges']] or 'none'}",
        f"- Saleor product types: {[e['node']['slug'] for e in present['productTypes']['edges']] or 'none'}",
        f"- Odoo category `{config['odoo']['category_root']}`: "
        f"{'exists' if odoo.search_count('product.category', [('complete_name', '=', config['odoo']['category_root'])]) else 'missing'}",
        f"- Odoo param `{config['odoo']['exclude_param']}`: {odoo.get_param(config['odoo']['exclude_param']) or 'unset'}",
        f"- Odoo external ids `{config['odoo']['external_id_module']}.*`: "
        f"{odoo.search_count('ir.model.data', [('module', '=', config['odoo']['external_id_module'])])}",
    ])
    return facts
