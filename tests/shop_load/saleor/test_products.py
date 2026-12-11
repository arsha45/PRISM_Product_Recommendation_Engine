"""shop_load/saleor/products.py: create input and diff."""

import copy

import pytest

from src.shop_load.plan.build_plan import build_plan
from src.shop_load.saleor.products import create_input, diff_products
from src.shop_load.saleor.setup import Ids


@pytest.fixture
def cfg(config):
    c = copy.deepcopy(config)
    c["saleor"].update(warehouse_slug="dc", shipping_zone="India")
    c["odoo"]["warehouse_code"] = "S010"
    return c

@pytest.fixture
def plan(rows, alts, cfg):
    return build_plan(rows, cfg, alts)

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
