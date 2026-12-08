"""Step logic with fake clients; no live calls."""

import copy
import json

import pytest

from src.loader.odoo_products import price_writes, template_values, variant_plan
from src.loader.odoo_stock import counts_to_apply
from src.loader.plan import build_plan
from src.loader.saleor_client import SaleorAmbiguous
from src.loader.saleor_media import process_product, todo_for
from src.loader.saleor_products import create_input, diff_products
from src.loader.saleor_setup import Ids, State, plan_actions


@pytest.fixture
def cfg(config):
    c = copy.deepcopy(config)
    c["saleor"].update(warehouse_slug="dc", shipping_zone="India")
    c["odoo"]["warehouse_code"] = "S010"
    return c


@pytest.fixture
def plan(rows, alts, cfg):
    return build_plan(rows, cfg, alts)


# ------------------------------------------------------------------ setup


def empty_state(**kw):
    base = dict(
        channels={"online": {"slug": "online", "isActive": True, "warehouses": [], "stockSettings": {},
                             "orderSettings": {}, "checkoutSettings": {}, "paymentSettings": {}}},
        warehouse={"id": "W", "slug": "dc", "externalReference": "S010"},
        zone={"id": "Z", "name": "India", "channels": [{"slug": "online"}], "warehouses": [{"slug": "dc"}],
              "shippingMethods": [{"id": "SM", "name": "Standard Delivery", "channelListings": [{"channel": {"slug": "online"}}]}]},
        tax_class_id="T", categories={}, attributes={}, product_types={})
    base.update(kw)
    return State(**base)


def test_setup_actions_from_scratch(plan, cfg):
    act = plan_actions(empty_state(), plan, cfg)
    assert not act.problems
    assert len(act.shared) == 3 and any("Standard Delivery" in a for a in act.shared)
    assert any("create channel `women`" in a for a in act.new)
    assert sum("create attribute" in a for a in act.new) == 10
    assert sum("create product type" in a for a in act.new) == 3


def test_setup_refuses_unlinked_warehouse_and_empty_choice(plan, cfg):
    act = plan_actions(empty_state(warehouse={"id": "W", "slug": "dc", "externalReference": "S001"}), plan, cfg)
    assert any("externalReference" in p for p in act.problems)
    c = copy.deepcopy(cfg)
    c["saleor"]["warehouse_slug"] = ""
    assert any("must be set" in p for p in plan_actions(empty_state(), plan, c).problems)


def test_setup_nothing_left_when_all_present(plan, cfg):
    women = {"slug": "women", "warehouses": [{"slug": "dc"}]}
    zone = empty_state().zone
    zone["channels"].append({"slug": "women"})
    zone["shippingMethods"][0]["channelListings"].append({"channel": {"slug": "women"}})
    cats = {s: {"id": s, "parent": None} for s in ["women"] + [c.slug for c in plan.categories]}
    attrs = {s: {"id": s, "values": {n: {"id": n, "slug": v} for v, n in a.values}} for s, a in plan.attributes.items()}
    types = {t["slug"]: {"id": t["slug"], "productAttributes": [{"slug": a["slug"]} for a in cfg["saleor"]["product_attributes"]],
                         "assignedVariantAttributes": [{"attribute": {"slug": a["slug"]}, "variantSelection": True}
                                                       for a in cfg["saleor"]["variant_attributes"]]}
             for t in cfg["saleor"]["product_types"]}
    st = empty_state(channels={**empty_state().channels, "women": women}, zone=zone, categories=cats,
                     attributes=attrs, product_types=types)
    act = plan_actions(st, plan, cfg)
    assert not act.shared and not act.new and not act.problems


# ------------------------------------------------------------------ saleor products


def fake_ids(plan):
    return Ids("CH", "W", {c.slug: "cat-" + c.slug for c in plan.categories},
               {"womens-apparel": "PT1", "womens-footwear": "PT2", "womens-accessories": "PT3"},
               {s: "A-" + s for s in plan.attributes},
               {s: {v: f"V-{s}-{v}" for v, _ in a.values} for s, a in plan.attributes.items()})


def test_create_input(plan, cfg):
    p = plan.products[0]
    inp = create_input(p, p.handle + "-w", fake_ids(plan), cfg)
    assert inp["slug"] == "dress-a-w" and inp["externalReference"] == "1" and inp["productType"] == "PT1"
    assert inp["category"] == "cat-women-clothing-dresses"
    assert {"id": "A-w-material", "dropdown": {"id": "V-w-material-cotton"}} in inp["attributes"]
    assert len(inp["attributes"]) == 1  # empty attributes stay unset
    v = inp["variants"][1]
    assert v["sku"] == v["externalReference"] == "s2" and v["name"] == "Red / M" and v["trackInventory"]
    assert v["channelListings"] == [{"channelId": "CH", "price": 1100}]
    assert v["attributes"][0] == {"id": "A-w-colour", "dropdown": {"id": "V-w-colour-red"}}
    assert inp["channelListings"][0]["channelId"] == "CH" and len(inp["channelListings"]) == 1
    assert {"key": "prism.content_hash", "value": p.content_hash} in inp["privateMetadata"]


def test_diff_products(plan):
    p1, p2, p3 = plan.products
    node = lambda p, h, ch=("women",): {"privateMetadata": [{"key": "prism.content_hash", "value": h}],
                                        "channelListings": [{"channel": {"slug": c}} for c in ch]}
    existing = {"1": [node(p1, p1.content_hash)], "2": [node(p2, "old")], "3": [node(p3, p3.content_hash, ("women", "online"))]}
    d = diff_products(plan, existing, "women")
    assert [p.handle for p, _ in d.unchanged] == ["dress-a"]
    assert [p.handle for p, _ in d.update] == ["pump-b", "ring-c"] and not d.create
    d = diff_products(plan, {"1": [node(p1, "x"), node(p1, "y")]}, "women")
    assert d.duplicates == ["1"] and [p.handle for p in d.create] == ["pump-b", "ring-c"]


# ------------------------------------------------------------------ media


class FakeSaleor:
    def __init__(self, ambiguous_on=()):
        self.media, self.meta, self.assigned, self.n = [], [], [], 0
        self.ambiguous_on = set(ambiguous_on)

    def upload(self, query, variables, file_var, filename, content, ctype):
        self.n += 1
        mid = f"M{self.n}"
        self.media.append(mid)
        if self.n in self.ambiguous_on:
            raise SaleorAmbiguous("timeout")
        return {"productMediaCreate": {"media": {"id": mid}, "errors": []}}

    def execute(self, query, variables):
        return {"product": {"media": [{"id": m} for m in self.media]}}

    def mutate(self, query, variables, root):
        if root == "updatePrivateMetadata":
            self.meta.append(json.loads(variables["input"][0]["value"]))
        else:
            self.assigned.append((variables["mediaId"], variables["variantId"]))
        return {"errors": []}


class FakeDownloader:
    def get(self, url):
        return b"img", "jpg"


def product_node(p, media_meta=None, media=()):
    return {"id": "P", "media": [{"id": m} for m in media],
            "privateMetadata": [{"key": "prism.media", "value": json.dumps(media_meta)}] if media_meta else [],
            "variants": [{"id": "VAR-" + v.sku, "sku": v.sku, "media": []} for v in p.variants]}


def test_media_upload_saves_after_every_image_and_assigns_colours(plan):
    p = plan.products[0]  # 2 images; first is "in Blue" -> 3 blue variants
    s = FakeSaleor()
    res = process_product(s, FakeDownloader(), p, product_node(p))
    assert res == {"uploaded": 2, "assigned": 3, "errors": []}
    assert s.meta == [{"https://x/a.jpg": "M1"}, {"https://x/a.jpg": "M1", "https://x/b.jpg": "M2"}]
    assert sorted(s.assigned) == [("M1", "VAR-s3"), ("M1", "VAR-s4"), ("M1", "VAR-s5")]


def test_media_skips_known_and_adopts_ambiguous_upload(plan):
    p = plan.products[0]
    node = product_node(p, {"https://x/a.jpg": "M0"}, media=["M0"])
    s = FakeSaleor(ambiguous_on={1})
    res = process_product(s, FakeDownloader(), p, node)
    assert res["uploaded"] == 1 and not res["errors"] and s.n == 1  # no duplicate upload
    assert s.meta[-1] == {"https://x/a.jpg": "M0", "https://x/b.jpg": "M1"}
    t = todo_for(p, node)
    assert [i.url for i in t.uploads] == ["https://x/b.jpg"] and len(t.assigns) == 3


# ------------------------------------------------------------------ odoo


def odoo_fixture(plan, cfg):
    attrs = {"W Colour": {"id": 1, "values": {"Red": 11, "Blue": 12, "SILVER": 13, "Gold": 14}},
             "W Size": {"id": 2, "values": {"S": 21, "M": 22, "L": 23, "XS": 24, "One Size": 25, "6.5": 26, "7": 27}}}
    for i, n in enumerate(cfg["odoo"]["descriptive_attributes"].values()):
        attrs[n] = {"id": 100 + i, "values": {"Cotton": 1000 + i}}
    p = plan.products[0]
    ptavs, n = {}, 0
    for aid, vids in ((1, [11, 12]), (2, [21, 22, 23])):
        for vid in vids:
            n += 1
            ptavs[n] = {"id": n, "attribute_id": [aid, "x"], "product_attribute_value_id": [vid, "x: y"], "price_extra": 0.0}
    by_val = {t["product_attribute_value_id"][0]: t["id"] for t in ptavs.values()}
    variants = [{"id": 500 + i, "active": True, "default_code": False,
                 "product_template_attribute_value_ids": [by_val[c], by_val[s]]}
                for i, (c, s) in enumerate([(11, 21), (11, 22), (11, 23), (12, 21), (12, 22), (12, 23)])]
    return attrs, p, ptavs, variants


def test_odoo_variant_plan_prunes_sparse_grid(plan, cfg):
    attrs, p, ptavs, variants = odoo_fixture(plan, cfg)
    prune, sku_of, lacking = variant_plan(p, variants, ptavs, plan, cfg, attrs)
    assert prune == [502]  # Red / L
    assert sku_of == {500: "s1", 501: "s2", 503: "s3", 504: "s4", 505: "s5"} and lacking == []


def test_odoo_price_writes_by_size(plan, cfg):
    attrs, p, ptavs, _ = odoo_fixture(plan, cfg)
    writes = price_writes(p, list(ptavs.values()), plan, cfg, attrs)
    assert writes == {100.0: [4], 200.0: [5]}  # M +100, L +200 (S and colours already 0)
    ptavs[4]["price_extra"], ptavs[5]["price_extra"] = 100.0, 200.0
    assert price_writes(p, list(ptavs.values()), plan, cfg, attrs) == {}


def test_odoo_template_values(plan, cfg):
    attrs, p, _, _ = odoo_fixture(plan, cfg)
    v = template_values(p, plan, cfg, attrs, {p.category_path: 77})
    assert v["categ_id"] == 77 and v["list_price"] == 1000.0 and v["detailed_type"] == "product"
    lines = [l[2] for l in v["attribute_line_ids"]]
    assert lines[0] == {"attribute_id": 1, "value_ids": [(6, 0, [11, 12])]}
    assert lines[1] == {"attribute_id": 2, "value_ids": [(6, 0, [21, 22, 23])]}
    assert len(lines) == 3  # colour, size, material (other descriptive attributes empty)


def test_counts_to_apply():
    assert counts_to_apply({1: 0, 2: 5, 3: 4}, {2: 5.0, 3: 1.0}, 72) == [
        {"product_id": 3, "location_id": 72, "inventory_quantity": 4}]
