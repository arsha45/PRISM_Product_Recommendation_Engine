"""Step 1 ``saleor-setup`` (docs/specs/shop_load.md §4): channel, warehouse/zone links, shipping listing,
categories, attributes and values, product types.

Everything is looked up by slug first and created only if missing; nothing existing is
renamed or deleted. Changes to shared objects (the reused warehouse, shipping zone and
shipping method) are listed separately in the report.

User decisions (2026-12-08): channel settings copied from ``online`` (tax configuration
stays Saleor's default: the app has no MANAGE_TAXES and the IN rate is 0%); a ``women``
listing is added to the zone's "Standard Delivery"; product types get the tax class
"India GST (included in price)".
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from src.shop_load.plan.model import Plan

logger = logging.getLogger(__name__)

ORDER_FIELDS = ["automaticallyConfirmAllNewOrders", "automaticallyFulfillNonShippableGiftCard", "expireOrdersAfter",
                "deleteExpiredOrdersAfter", "markAsPaidStrategy", "allowUnpaidOrders",
                "includeDraftOrderInVoucherUsage", "draftOrderLinePriceFreezePeriod",
                "useLegacyLineDiscountPropagation"]
CHECKOUT_FIELDS = ["useLegacyErrorFlow", "automaticallyCompleteFullyPaidCheckouts", "allowLegacyGiftCardUse"]
PAYMENT_FIELDS = ["defaultTransactionFlowStrategy", "releaseFundsForExpiredCheckouts", "checkoutTtlBeforeReleasingFunds"]
VALUE_CHUNK = 100

Q_CHANNELS = """query SetupChannels { channels { id slug name isActive currencyCode defaultCountry { code }
  warehouses { id slug } stockSettings { allocationStrategy }
  orderSettings { %s } checkoutSettings { %s } paymentSettings { %s } } }""" % (
    " ".join(ORDER_FIELDS), " ".join(CHECKOUT_FIELDS), " ".join(PAYMENT_FIELDS))
Q_WAREHOUSES = """query SetupWarehouses($first: Int, $after: String) { warehouses(first: $first, after: $after) {
  pageInfo { hasNextPage endCursor } edges { node { id slug name externalReference } } } }"""
Q_ZONES = """query SetupZones($first: Int, $after: String) { shippingZones(first: $first, after: $after) {
  pageInfo { hasNextPage endCursor } edges { node { id name channels { id slug } warehouses { id slug }
  shippingMethods { id name channelListings { channel { id slug } price { amount } } } } } } }"""
Q_TAX = """query SetupTax($first: Int, $after: String) { taxClasses(first: $first, after: $after) {
  pageInfo { hasNextPage endCursor } edges { node { id name } } } }"""
Q_CATEGORIES = """query SetupCategories($slugs: [String!], $first: Int, $after: String) {
  categories(filter: {slugs: $slugs}, first: $first, after: $after) {
  pageInfo { hasNextPage endCursor } edges { node { id slug name parent { slug } } } } }"""
Q_ATTRIBUTES = """query SetupAttributes($slugs: [String!], $first: Int, $after: String) {
  attributes(filter: {slugs: $slugs}, first: $first, after: $after) {
  pageInfo { hasNextPage endCursor } edges { node { id slug name type inputType } } } }"""
Q_CHOICES = """query SetupChoices($slug: String!, $first: Int, $after: String) { attribute(slug: $slug) {
  choices(first: $first, after: $after) { pageInfo { hasNextPage endCursor } edges { node { id name slug } } } } }"""
Q_TYPES = """query SetupTypes($slugs: [String!], $first: Int, $after: String) {
  productTypes(filter: {slugs: $slugs}, first: $first, after: $after) {
  pageInfo { hasNextPage endCursor } edges { node { id slug name hasVariants taxClass { id name }
  productAttributes { id slug } assignedVariantAttributes { attribute { id slug } variantSelection } } } } }"""

M_CHANNEL_CREATE = """mutation ChannelCreate($input: ChannelCreateInput!) { channelCreate(input: $input) {
  channel { id } errors { field message code } } }"""
M_CHANNEL_UPDATE = """mutation ChannelUpdate($id: ID!, $input: ChannelUpdateInput!) { channelUpdate(id: $id, input: $input) {
  channel { id } errors { field message code } } }"""
M_SHIPPING_LISTING = """mutation ShippingListing($id: ID!, $input: ShippingMethodChannelListingInput!) {
  shippingMethodChannelListingUpdate(id: $id, input: $input) { shippingMethod { id } errors { field message code } } }"""
M_CATEGORY = """mutation CategoryCreate($input: CategoryInput!, $parent: ID) { categoryCreate(input: $input, parent: $parent) {
  category { id slug } errors { field message code } } }"""
M_ATTRIBUTE = """mutation AttributeCreate($input: AttributeCreateInput!) { attributeCreate(input: $input) {
  attribute { id slug } errors { field message code } } }"""
M_ATTRIBUTE_VALUES = """mutation AttributeAddValues($id: ID!, $input: AttributeUpdateInput!) { attributeUpdate(id: $id, input: $input) {
  attribute { id } errors { field message code } } }"""
M_TYPE = """mutation ProductTypeCreate($input: ProductTypeInput!) { productTypeCreate(input: $input) {
  productType { id } errors { field message code } } }"""
M_ASSIGN = """mutation AttributeAssign($productTypeId: ID!, $operations: [ProductAttributeAssignInput!]!) {
  productAttributeAssign(productTypeId: $productTypeId, operations: $operations) { errors { field message code } } }"""
M_SELECTION = """mutation VariantSelection($productTypeId: ID!, $operations: [ProductAttributeAssignmentUpdateInput!]!) {
  productAttributeAssignmentUpdate(productTypeId: $productTypeId, operations: $operations) { errors { field message code } } }"""


@dataclass
class State:
    channels: dict[str, dict]
    warehouse: dict | None
    zone: dict | None
    tax_class_id: str | None
    categories: dict[str, dict]                 # slug -> node
    attributes: dict[str, dict]                 # slug -> node + "values": {name: {id, slug}}
    product_types: dict[str, dict]


@dataclass
class Ids:
    """What steps 2–3 need; built by :func:`resolve_ids`."""
    channel_id: str
    warehouse_id: str
    categories: dict[str, str]
    product_types: dict[str, str]
    attributes: dict[str, str]
    values: dict[str, dict[str, str]]           # attr slug -> value slug (plan) -> value id


@dataclass
class Actions:
    shared: list[str] = field(default_factory=list)
    new: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def read_state(saleor, plan: Plan, config: dict) -> State:
    sal = config["saleor"]
    channels = {c["slug"]: c for c in saleor.execute(Q_CHANNELS)["channels"]}
    warehouse = next((w for w in saleor.paginate(Q_WAREHOUSES, {}, ["warehouses"])
                      if w["slug"] == sal["warehouse_slug"]), None)
    zone = next((z for z in saleor.paginate(Q_ZONES, {}, ["shippingZones"]) if z["name"] == sal["shipping_zone"]), None)
    tax = next((t["id"] for t in saleor.paginate(Q_TAX, {}, ["taxClasses"]) if t["name"] == sal["tax_class"]), None)
    cat_slugs = [sal["category_root"]["slug"]] + [c.slug for c in plan.categories]
    categories = {c["slug"]: c for c in saleor.paginate(Q_CATEGORIES, {"slugs": cat_slugs}, ["categories"])}
    attributes = {a["slug"]: a for a in saleor.paginate(Q_ATTRIBUTES, {"slugs": list(plan.attributes)}, ["attributes"])}
    for slug, a in attributes.items():
        a["values"] = {v["name"]: v for v in saleor.paginate(Q_CHOICES, {"slug": slug}, ["attribute", "choices"])}
    types = {t["slug"]: t for t in saleor.paginate(Q_TYPES, {"slugs": [t["slug"] for t in sal["product_types"]]},
                                                   ["productTypes"])}
    return State(channels, warehouse, zone, tax, categories, attributes, types)


def plan_actions(state: State, plan: Plan, config: dict) -> Actions:
    """PURE: what step 1 would do, given what Saleor has."""
    sal, odoo_cfg = config["saleor"], config["odoo"]
    ch = sal["channel"]
    act = Actions()
    if not sal["warehouse_slug"] or not sal["shipping_zone"] or not odoo_cfg["warehouse_code"]:
        act.problems.append("saleor.warehouse_slug, saleor.shipping_zone and odoo.warehouse_code must be set (plan step)")
        return act
    wh, zone = state.warehouse, state.zone
    if wh is None:
        act.problems.append(f"Saleor warehouse {sal['warehouse_slug']!r} not found")
    elif (wh["externalReference"] or "") != odoo_cfg["warehouse_code"]:
        act.problems.append(f"warehouse {wh['slug']} externalReference {wh['externalReference']!r} != Odoo code "
                            f"{odoo_cfg['warehouse_code']!r}; link it with prism-sync scripts/try_ingress.py link-warehouses")
    if zone is None:
        act.problems.append(f"shipping zone {sal['shipping_zone']!r} not found")
    elif wh and wh["slug"] not in {w["slug"] for w in zone["warehouses"]}:
        act.problems.append(f"shipping zone {zone['name']} does not include warehouse {wh['slug']}")
    if state.tax_class_id is None:
        act.problems.append(f"tax class {sal['tax_class']!r} not found")
    src = state.channels.get(ch["copy_settings_from"])
    if src is None:
        act.problems.append(f"channel {ch['copy_settings_from']!r} (to copy settings from) not found")

    women = state.channels.get(ch["slug"])
    if women is None:
        act.new.append(f"create channel `{ch['slug']}` ({ch['name']}, {ch['currency']}, {ch['country']}), "
                       f"settings copied from `{ch['copy_settings_from']}`")
        if wh:
            act.shared.append(f"add warehouse `{wh['slug']}` to channel `{ch['slug']}` (its other channels stay)")
        if zone:
            act.shared.append(f"add channel `{ch['slug']}` to shipping zone `{zone['name']}` (its other channels stay)")
    else:
        if wh and wh["slug"] not in {w["slug"] for w in women["warehouses"]}:
            act.shared.append(f"add warehouse `{wh['slug']}` to channel `{ch['slug']}`")
        if zone and ch["slug"] not in {c["slug"] for c in zone["channels"]}:
            act.shared.append(f"add channel `{ch['slug']}` to shipping zone `{zone['name']}`")
    if zone:
        methods = {m["name"]: m for m in zone["shippingMethods"]}
        for want in sal["shipping_method_listings"]:
            m = methods.get(want["method"])
            if m is None:
                act.problems.append(f"shipping method {want['method']!r} not in zone {zone['name']}")
            elif ch["slug"] not in {l["channel"]["slug"] for l in m["channelListings"]}:
                act.shared.append(f"list shipping method `{m['name']}` in `{ch['slug']}` at ₹{want['price']} "
                                  f"(its other listings stay)")

    root = sal["category_root"]["slug"]
    missing_cats = [s for s in [root] + [c.slug for c in plan.categories] if s not in state.categories]
    if missing_cats:
        act.new.append(f"create {len(missing_cats)} categories (root `{root}` + {len(plan.categories)} below it)"
                       if len(missing_cats) == len(plan.categories) + 1 else
                       f"create {len(missing_cats)} missing categories: {missing_cats[:5]}…")
    for slug, attr in plan.attributes.items():
        have = state.attributes.get(slug)
        if have is None:
            act.new.append(f"create attribute `{slug}` ({attr.name}, DROPDOWN) with {len(attr.values)} values")
        else:
            missing = [n for _, n in attr.values if n not in have["values"]]
            extra = [n for n in have["values"] if n not in {n for _, n in attr.values}]
            if missing:
                act.new.append(f"add {len(missing)} values to attribute `{slug}`")
            if extra:
                act.problems.append(f"attribute `{slug}` has {len(extra)} values not in the catalogue (left as is): {extra[:5]}")
    for t in sal["product_types"]:
        have = state.product_types.get(t["slug"])
        if have is None:
            act.new.append(f"create product type `{t['slug']}` ({t['name']}), tax class {sal['tax_class']!r}")
        else:
            attrs = {a["slug"] for a in have["productAttributes"]}
            var = {a["attribute"]["slug"]: a["variantSelection"] for a in have["assignedVariantAttributes"]}
            for a in sal["product_attributes"]:
                if a["slug"] not in attrs:
                    act.new.append(f"assign product attribute `{a['slug']}` to `{t['slug']}`")
            for a in sal["variant_attributes"]:
                if not var.get(a["slug"]):
                    act.new.append(f"assign variant selection attribute `{a['slug']}` to `{t['slug']}`")
    return act


def apply_actions(saleor, state: State, plan: Plan, config: dict) -> None:
    sal = config["saleor"]
    ch = sal["channel"]
    wh, zone = state.warehouse, state.zone

    # channel + additive links
    women = state.channels.get(ch["slug"])
    if women is None:
        src = state.channels[ch["copy_settings_from"]]
        inp = {
            "name": ch["name"], "slug": ch["slug"], "currencyCode": ch["currency"], "defaultCountry": ch["country"],
            "isActive": src["isActive"], "addWarehouses": [wh["id"]], "addShippingZones": [zone["id"]],
            "stockSettings": src["stockSettings"],
            "orderSettings": {k: v for k, v in src["orderSettings"].items() if v is not None},
            "checkoutSettings": {k: v for k, v in src["checkoutSettings"].items() if v is not None},
            "paymentSettings": {k: v for k, v in src["paymentSettings"].items() if v is not None},
        }
        channel_id = saleor.mutate(M_CHANNEL_CREATE, {"input": inp}, "channelCreate")["channel"]["id"]
        logger.info("created channel %s", ch["slug"])
    else:
        channel_id = women["id"]
        add = {}
        if wh["slug"] not in {w["slug"] for w in women["warehouses"]}:
            add["addWarehouses"] = [wh["id"]]
        if ch["slug"] not in {c["slug"] for c in zone["channels"]}:
            add["addShippingZones"] = [zone["id"]]
        if add:
            saleor.mutate(M_CHANNEL_UPDATE, {"id": channel_id, "input": add}, "channelUpdate")
            logger.info("channel %s: %s", ch["slug"], ", ".join(add))
    methods = {m["name"]: m for m in zone["shippingMethods"]}
    for want in sal["shipping_method_listings"]:
        m = methods[want["method"]]
        if ch["slug"] not in {l["channel"]["slug"] for l in m["channelListings"]}:
            saleor.mutate(M_SHIPPING_LISTING, {"id": m["id"], "input": {"addChannels": [
                {"channelId": channel_id, "price": want["price"]}]}}, "shippingMethodChannelListingUpdate")
            logger.info("listed shipping method %s in %s", m["name"], ch["slug"])

    # categories, parents first
    ids = {s: c["id"] for s, c in state.categories.items()}
    root = sal["category_root"]
    if root["slug"] not in ids:
        ids[root["slug"]] = saleor.mutate(M_CATEGORY, {"input": {"name": root["name"], "slug": root["slug"]}},
                                          "categoryCreate")["category"]["id"]
    created = 0
    for c in plan.categories:
        if c.slug not in ids:
            ids[c.slug] = saleor.mutate(M_CATEGORY, {"input": {"name": c.name, "slug": c.slug},
                                                     "parent": ids[c.parent_slug]}, "categoryCreate")["category"]["id"]
            created += 1
    logger.info("categories: %d created", created)

    # attributes and values (values in plan order; chunks keep the request small)
    attr_ids = {}
    for slug, attr in plan.attributes.items():
        have = state.attributes.get(slug)
        names = [n for _, n in attr.values]
        if have is None:
            first, rest = names[:VALUE_CHUNK], names[VALUE_CHUNK:]
            attr_ids[slug] = saleor.mutate(M_ATTRIBUTE, {"input": {
                "name": attr.name, "slug": slug, "type": "PRODUCT_TYPE", "inputType": "DROPDOWN",
                "filterableInStorefront": True, "visibleInStorefront": True,
                "values": [{"name": n} for n in first]}}, "attributeCreate")["attribute"]["id"]
            logger.info("created attribute %s", slug)
        else:
            attr_ids[slug] = have["id"]
            rest = [n for n in names if n not in have["values"]]
        for i in range(0, len(rest), VALUE_CHUNK):
            saleor.mutate(M_ATTRIBUTE_VALUES, {"id": attr_ids[slug], "input": {
                "addValues": [{"name": n} for n in rest[i:i + VALUE_CHUNK]]}}, "attributeUpdate")
        if rest:
            logger.info("attribute %s: %d values added", slug, len(rest))

    # product types
    prod_attr_ids = [attr_ids[a["slug"]] for a in sal["product_attributes"]]
    var_attr_ids = [attr_ids[a["slug"]] for a in sal["variant_attributes"]]
    for t in sal["product_types"]:
        have = state.product_types.get(t["slug"])
        if have is None:
            type_id = saleor.mutate(M_TYPE, {"input": {
                "name": t["name"], "slug": t["slug"], "kind": "NORMAL", "hasVariants": True,
                "productAttributes": prod_attr_ids, "variantAttributes": var_attr_ids,
                "taxClass": state.tax_class_id}}, "productTypeCreate")["productType"]["id"]
            logger.info("created product type %s", t["slug"])
            missing_prod, missing_var = [], var_attr_ids
        else:
            type_id = have["id"]
            got_prod = {a["id"] for a in have["productAttributes"]}
            got_var = {a["attribute"]["id"]: a["variantSelection"] for a in have["assignedVariantAttributes"]}
            missing_prod = [i for i in prod_attr_ids if i not in got_prod]
            to_assign = [i for i in var_attr_ids if i not in got_var]
            missing_var = [i for i in var_attr_ids if not got_var.get(i)]
            ops = [{"id": i, "type": "PRODUCT"} for i in missing_prod] + \
                  [{"id": i, "type": "VARIANT", "variantSelection": True} for i in to_assign]
            if ops:
                saleor.mutate(M_ASSIGN, {"productTypeId": type_id, "operations": ops}, "productAttributeAssign")
        if missing_var:
            saleor.mutate(M_SELECTION, {"productTypeId": type_id, "operations": [
                {"id": i, "variantSelection": True} for i in missing_var]}, "productAttributeAssignmentUpdate")


def check_structure(state: State, plan: Plan, config: dict, report) -> None:
    """§8 'Saleor structure' (+ the slug check of §3)."""
    sal = config["saleor"]
    root = sal["category_root"]["slug"]
    cats = [c for c in plan.categories if c.slug in state.categories]
    parents_ok = all((state.categories[c.slug]["parent"] or {}).get("slug") == c.parent_slug for c in cats)
    report.check("saleor categories", root in state.categories and len(cats) == len(plan.categories) and parents_ok,
                 f"root {'present' if root in state.categories else 'MISSING'}; {len(cats)}/{len(plan.categories)} "
                 f"below it; parents {'ok' if parents_ok else 'WRONG'}")
    types = [t["slug"] for t in sal["product_types"] if t["slug"] in state.product_types]
    report.check("saleor product types", len(types) == len(sal["product_types"]), f"{len(types)}/{len(sal['product_types'])}")
    bad = {}
    for slug, attr in plan.attributes.items():
        have = state.attributes.get(slug, {}).get("values", {})
        want = config["expected"]["attribute_values"].get(slug, len(attr.values))
        if len(have) != want or any(n not in have for _, n in attr.values):
            bad[slug] = f"{len(have)} (expected {want})"
        else:
            diff = [n for s, n in attr.values if have[n]["slug"] != s]
            if diff:
                bad[slug] = f"Saleor slug differs for {diff[:3]}"
    report.check("saleor attributes", len(state.attributes) == len(plan.attributes) and not bad,
                 f"{len(state.attributes)}/{len(plan.attributes)} attributes; value counts and slugs "
                 + ("match" if not bad else f"differ: {bad}"))


def resolve_ids(saleor, plan: Plan, config: dict) -> Ids:
    state = read_state(saleor, plan, config)
    sal = config["saleor"]
    women = state.channels.get(sal["channel"]["slug"])
    missing = []
    if women is None:
        missing.append("channel")
    missing += [c.slug for c in plan.categories if c.slug not in state.categories][:3]
    missing += [s for s in plan.attributes if s not in state.attributes]
    missing += [t["slug"] for t in sal["product_types"] if t["slug"] not in state.product_types]
    values: dict[str, dict[str, str]] = {}
    for slug, attr in plan.attributes.items():
        have = state.attributes.get(slug, {}).get("values", {})
        values[slug] = {s: have[n]["id"] for s, n in attr.values if n in have}
        if len(values[slug]) != len(attr.values):
            missing.append(f"values of {slug}")
    if missing or state.warehouse is None:
        raise SystemExit(f"Saleor setup incomplete ({', '.join(missing) or 'warehouse'}): run saleor-setup --apply first")
    return Ids(women["id"], state.warehouse["id"], {s: c["id"] for s, c in state.categories.items()},
               {s: t["id"] for s, t in state.product_types.items()},
               {s: a["id"] for s, a in state.attributes.items()}, values)


def run(ctx) -> None:
    saleor, plan, config, report = ctx.saleor, ctx.full_plan, ctx.config, ctx.report
    state = read_state(saleor, plan, config)
    act = plan_actions(state, plan, config)
    report.section("Changes to shared objects (confirm separately)", [f"- {a}" for a in act.shared] or ["None."])
    report.section("New women objects", [f"- {a}" for a in act.new] or ["None (all present)."])
    report.count("shared-object changes", len(act.shared))
    report.count("new-object actions", len(act.new))
    for p in act.problems:
        report.problem(p)
    if not ctx.apply:
        logger.info("dry run: %d shared changes, %d new-object actions", len(act.shared), len(act.new))
        for a in act.shared + act.new:
            logger.info("  would: %s", a)
        return
    if any("must be set" in p or "not found" in p or "externalReference" in p or "does not include" in p
           for p in act.problems):
        raise SystemExit("refusing to apply: fix the problems above first")
    apply_actions(saleor, state, plan, config)
    after = read_state(saleor, plan, config)
    check_structure(after, plan, config, report)
    left = plan_actions(after, plan, config)
    report.check("saleor-setup idempotent", not left.shared and not left.new,
                 f"{len(left.shared) + len(left.new)} actions left after apply")
