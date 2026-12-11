"""Step 2 ``saleor-products`` (docs/specs/shop_load.md §5.1): products, variants and women prices.

Products are keyed by ``externalReference`` = product_id; an existing product is updated
only when its ``prism.content_hash`` differs. A slug owned by another product becomes
``<handle>-w``. Per-item errors are reported and the run continues (exit 1 at the end).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from src.clients.saleor_admin import SaleorAmbiguous, SaleorError
from src.common.keys import colourway_key
from src.shop_load import id_map
from src.shop_load.plan.model import Plan, Product
from src.shop_load.saleor.read import private, read_women, variant_price
from src.shop_load.saleor.setup import Ids, resolve_ids
from src.shop_load.server_checks import slug_owners

logger = logging.getLogger(__name__)

M_BULK = """mutation ProductBulkCreate($products: [ProductBulkCreateInput!]!) {
  productBulkCreate(errorPolicy: REJECT_FAILED_ROWS, products: $products) {
    count results { product { id slug externalReference } errors { path message code } }
    errors { path message code } } }"""
M_UPDATE = """mutation ProductUpdate($id: ID!, $input: ProductInput!) { productUpdate(id: $id, input: $input) {
  product { id } errors { field message code } } }"""
M_LISTING = """mutation ProductListing($id: ID!, $input: ProductChannelListingUpdateInput!) {
  productChannelListingUpdate(id: $id, input: $input) { product { id } errors { field message code } } }"""
M_VARIANTS_CREATE = """mutation VariantsCreate($product: ID!, $variants: [ProductVariantBulkCreateInput!]!) {
  productVariantBulkCreate(product: $product, variants: $variants, errorPolicy: REJECT_FAILED_ROWS) {
    results { productVariant { id sku } errors { field message code } } errors { field message code } } }"""
M_VARIANTS_UPDATE = """mutation VariantsUpdate($product: ID!, $variants: [ProductVariantBulkUpdateInput!]!) {
  productVariantBulkUpdate(product: $product, variants: $variants, errorPolicy: REJECT_FAILED_ROWS) {
    results { productVariant { id sku } errors { field message code } } errors { field message code } } }"""
M_VARIANT_PRICE = """mutation VariantPrice($id: ID!, $input: [ProductVariantChannelListingAddInput!]!) {
  productVariantChannelListingUpdate(id: $id, input: $input) { variant { id } errors { field message code } } }"""
M_META = """mutation Meta($id: ID!, $input: [MetadataInput!]!) { updateMetadata(id: $id, input: $input) {
  errors { field message code } } }"""
M_PRIVATE = """mutation PrivateMeta($id: ID!, $input: [MetadataInput!]!) { updatePrivateMetadata(id: $id, input: $input) {
  errors { field message code } } }"""


@dataclass
class Diff:
    create: list[Product] = field(default_factory=list)
    update: list[tuple[Product, dict]] = field(default_factory=list)
    unchanged: list[tuple[Product, dict]] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)


def diff_products(plan: Plan, existing: dict[str, list[dict]], channel: str) -> Diff:
    """PURE: which selected products to create / update / leave."""
    d = Diff()
    for p in plan.products:
        nodes = existing.get(p.product_id, [])
        if len(nodes) > 1:
            d.duplicates.append(p.product_id)
            continue
        if not nodes:
            d.create.append(p)
            continue
        node = nodes[0]
        listed = [l["channel"]["slug"] for l in node["channelListings"]]
        if private(node, "prism.content_hash") == p.content_hash and listed == [channel]:
            d.unchanged.append((p, node))
        else:
            d.update.append((p, node))
    return d


def metadata(p: Product, config: dict) -> list[dict]:
    return [{"key": "source_commit", "value": config["source_commit"]},
            {"key": "source_handle", "value": p.handle}, {"key": "source_url", "value": p.source_url}]


def _attr_inputs(p: Product, ids: Ids) -> list[dict]:
    return [{"id": ids.attributes[a], "dropdown": {"id": ids.values[a][v]}} for a, v in p.attrs.items() if v]


def _variant_attrs(v, ids: Ids, config: dict) -> list[dict]:
    colour, size = (a["slug"] for a in config["saleor"]["variant_attributes"])
    return [{"id": ids.attributes[colour], "dropdown": {"id": ids.values[colour][v.colour_slug]}},
            {"id": ids.attributes[size], "dropdown": {"id": ids.values[size][v.size_slug]}}]


def create_input(p: Product, slug: str, ids: Ids, config: dict) -> dict:
    return {
        "productType": ids.product_types[p.product_type], "category": ids.categories[p.category_slug],
        "name": p.title, "slug": slug, "description": p.description_json, "externalReference": p.product_id,
        "attributes": _attr_inputs(p, ids), "metadata": metadata(p, config),
        "privateMetadata": [{"key": "prism.content_hash", "value": p.content_hash}],
        "channelListings": [{"channelId": ids.channel_id, "isPublished": True, "visibleInListings": True,
                             "isAvailableForPurchase": True}],
        "variants": [{"sku": v.sku, "externalReference": v.sku, "name": v.name, "trackInventory": True,
                      "attributes": _variant_attrs(v, ids, config),
                      "channelListings": [{"channelId": ids.channel_id, "price": v.price}]} for v in p.variants],
    }


def choose_slugs(saleor, products: list[Product], suffix: str, report) -> dict[str, str]:
    """handle -> slug for new products; ``<handle>-w`` when another product owns the handle."""
    owners = slug_owners(saleor, [p.handle for p in products])
    slugs = {}
    taken = [p for p in products if p.handle in owners and owners[p.handle] != p.product_id]
    alt_owners = slug_owners(saleor, [p.handle + suffix for p in taken]) if taken else {}
    for p in products:
        slugs[p.handle] = p.handle
    for p in taken:
        alt = p.handle + suffix
        if alt in alt_owners and alt_owners[alt] != p.product_id:
            report.problem(f"{p.handle}: slug and {alt} both taken; product skipped")
            slugs.pop(p.handle)
        else:
            slugs[p.handle] = alt
    if taken:
        report.table("Slug clashes (-w)", ["handle", "owner externalReference", "slug used"],
                     [[p.handle, owners[p.handle], slugs.get(p.handle, "— skipped —")] for p in taken])
    report.count("slug clashes (-w)", len(taken))
    return slugs


def update_product(saleor, p: Product, node: dict, ids: Ids, config: dict, report) -> None:
    channel = config["saleor"]["channel"]["slug"]
    if node["productType"]["slug"] != p.product_type:
        report.problem(f"{p.handle}: product type is {node['productType']['slug']}, plan says {p.product_type} "
                       f"(Saleor cannot change it; left as is)")
    saleor.mutate(M_UPDATE, {"id": node["id"], "input": {
        "name": p.title, "description": p.description_json, "category": ids.categories[p.category_slug],
        "attributes": _attr_inputs(p, ids)}}, "productUpdate")
    saleor.mutate(M_META, {"id": node["id"], "input": metadata(p, config)}, "updateMetadata")
    listed = {l["channel"]["slug"] for l in node["channelListings"]}
    if listed - {channel}:
        report.problem(f"{p.handle}: also listed in {sorted(listed - {channel})} (not removed by the loader)")
    saleor.mutate(M_LISTING, {"id": node["id"], "input": {"updateChannels": [{
        "channelId": ids.channel_id, "isPublished": True, "visibleInListings": True,
        "isAvailableForPurchase": True}]}}, "productChannelListingUpdate")
    have = {v["sku"]: v for v in node["variants"]}
    want = {v.sku: v for v in p.variants}
    new = [v for v in p.variants if v.sku not in have]
    if new:
        r = saleor.execute(M_VARIANTS_CREATE, {"product": node["id"], "variants": [
            {"sku": v.sku, "externalReference": v.sku, "name": v.name, "trackInventory": True,
             "attributes": _variant_attrs(v, ids, config),
             "channelListings": [{"channelId": ids.channel_id, "price": v.price}]} for v in new]})
        for res in r["productVariantBulkCreate"]["results"]:
            for e in res["errors"]:
                report.problem(f"{p.handle}: variant create: {e}")
    upd = [{"id": have[s]["id"], "name": v.name, "attributes": _variant_attrs(v, ids, config)}
           for s, v in want.items() if s in have]
    if upd:
        r = saleor.execute(M_VARIANTS_UPDATE, {"product": node["id"], "variants": upd})
        for res in r["productVariantBulkUpdate"]["results"]:
            for e in res["errors"]:
                report.problem(f"{p.handle}: variant update: {e}")
    for s, v in want.items():
        if s in have and variant_price(have[s], channel) != v.price:
            saleor.mutate(M_VARIANT_PRICE, {"id": have[s]["id"], "input": [
                {"channelId": ids.channel_id, "price": v.price}]}, "productVariantChannelListingUpdate")
    extra = sorted(set(have) - set(want))
    if extra:
        report.problem(f"{p.handle}: Saleor has variants not in the catalogue (left as is): {extra[:5]}")
    saleor.mutate(M_PRIVATE, {"id": node["id"], "input": [{"key": "prism.content_hash", "value": p.content_hash}]},
                  "updatePrivateMetadata")


def check_products(plan: Plan, existing: dict[str, list[dict]], config: dict, report, *, full: bool) -> None:
    """§8 Saleor counts / prices / channels for the selected products."""
    channel = config["saleor"]["channel"]["slug"]
    found = [existing[p.product_id][0] for p in plan.products if len(existing.get(p.product_id, [])) == 1]
    dup = [p.product_id for p in plan.products if len(existing.get(p.product_id, [])) > 1]
    report.check("saleor products", len(found) == len(plan.products) and not dup,
                 f"{len(found)}/{len(plan.products)} found once; duplicates {len(dup)}"
                 + (f"; women products in Saleor {sum(len(v) for v in existing.values())} "
                    f"(expected {config['expected']['products']})" if full else ""))
    sku_seen: dict[str, int] = {}
    for nodes in existing.values():
        for n in nodes:
            for v in n["variants"]:
                sku_seen[v["sku"]] = sku_seen.get(v["sku"], 0) + 1
    skus = [v.sku for v in plan.variants]
    once = sum(1 for s in skus if sku_seen.get(s) == 1)
    report.check("saleor variants", once == len(skus),
                 f"{once}/{len(skus)} catalogue SKUs found exactly once"
                 + (f"; women variants in Saleor {sum(sku_seen.values())} (expected {config['expected']['variants']})"
                    if full else ""))
    by_sku = {v["sku"]: v for n in found for v in n["variants"]}
    wrong = [v.sku for v in plan.variants if v.sku in by_sku and variant_price(by_sku[v.sku], channel) != v.price]
    report.check("saleor prices", not wrong and len(by_sku) >= once,
                 f"{len(by_sku) - len(wrong)} variants at price_inr in `{channel}`; wrong {len(wrong)} {wrong[:3]}")
    other = [n["slug"] for n in found if [l["channel"]["slug"] for l in n["channelListings"]] != [channel]]
    report.check("saleor channels", not other, f"listed in `{channel}` only: {len(found) - len(other)}; "
                                               f"other/missing listings: {len(other)} {other[:3]}")


def id_map_rows(plan: Plan, existing: dict[str, list[dict]]) -> dict[str, dict]:
    rows = {}
    for p in plan.products:
        nodes = existing.get(p.product_id, [])
        if len(nodes) != 1:
            continue
        variants = {v["sku"]: v["id"] for v in nodes[0]["variants"]}
        for v in p.variants:
            if v.sku in variants:
                rows[v.sku] = {"product_id": p.product_id, "colourway_key": colourway_key(p.product_id, v.color),
                               "saleor_product_id": nodes[0]["id"], "saleor_variant_id": variants[v.sku],
                               "saleor_slug": nodes[0]["slug"]}
    return rows


def run(ctx) -> None:
    saleor, plan, config, report = ctx.saleor, ctx.plan, ctx.config, ctx.report
    sal = config["saleor"]
    channel = sal["channel"]["slug"]
    existing = read_women(saleor, config)
    d = diff_products(plan, existing, channel)
    for pid in d.duplicates:
        report.problem(f"product_id {pid} exists more than once in Saleor (skipped)")
    report.count("to create", len(d.create))
    report.count("to update", len(d.update))
    report.count("unchanged", len(d.unchanged))
    logger.info("products: %d to create, %d to update, %d unchanged", len(d.create), len(d.update), len(d.unchanged))
    slugs = choose_slugs(saleor, d.create, sal["slug_clash_suffix"], report)
    if d.update:
        report.table("Products to update", ["handle", "reason"],
                     [[p.handle, "content hash differs" if private(n, "prism.content_hash") != p.content_hash
                       else "channel listings differ"] for p, n in d.update[:200]])
    if not ctx.apply:
        return

    ids = resolve_ids(saleor, ctx.full_plan, config)
    todo = [p for p in d.create if p.handle in slugs]
    chunk = sal["product_chunk"]
    created = failed = 0
    for i in range(0, len(todo), chunk):
        part = todo[i:i + chunk]
        try:
            r = saleor.execute(M_BULK, {"products": [create_input(p, slugs[p.handle], ids, config) for p in part]})
        except SaleorAmbiguous as exc:
            report.problem(f"chunk {i // chunk + 1}: {exc}; re-run saleor-products to pick up what was created")
            failed += len(part)
            continue
        except SaleorError as exc:
            report.problem(f"chunk {i // chunk + 1} ({part[0].handle}…): {exc}")
            failed += len(part)
            continue
        res = r["productBulkCreate"]
        for p, item in zip(part, res["results"]):
            if item["product"] and not item["errors"]:
                created += 1
            else:
                failed += 1
                report.problem(f"{p.handle}: " + "; ".join(f"{e['path']}: {e['code']} {e['message']}" for e in item["errors"]))
        logger.info("  created %d/%d (failed %d)", created, len(todo), failed)
    updated = 0
    for p, node in d.update:
        try:
            update_product(saleor, p, node, ids, config, report)
            updated += 1
        except SaleorError as exc:
            report.problem(f"{p.handle}: update failed: {exc}")
    report.count("created", created)
    report.count("updated", updated)
    report.count("failed", failed)

    after = read_women(saleor, config)
    rows = id_map_rows(plan, after)
    n = id_map.upsert(config["id_map"], rows, config["source_commit"])
    report.count("id_map rows written / total", f"{len(rows)} / {n}")
    check_products(plan, after, config, report, full=len(plan.products) == len(ctx.full_plan.products))
    again = diff_products(plan, after, channel)
    report.check("saleor-products idempotent", not again.create and not again.update,
                 f"a re-run would create {len(again.create)}, update {len(again.update)}, "
                 f"leave {len(again.unchanged)} unchanged")
