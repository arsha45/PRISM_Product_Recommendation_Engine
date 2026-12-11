"""shop_load/saleor/setup.py: setup actions."""

import copy

import pytest

from src.shop_load.plan.build_plan import build_plan
from src.shop_load.saleor.setup import State, plan_actions


@pytest.fixture
def cfg(config):
    c = copy.deepcopy(config)
    c["saleor"].update(warehouse_slug="dc", shipping_zone="India")
    c["odoo"]["warehouse_code"] = "S010"
    return c

@pytest.fixture
def plan(rows, alts, cfg):
    return build_plan(rows, cfg, alts)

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
