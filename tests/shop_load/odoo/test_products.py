"""shop_load/odoo/products.py: variants, prices, template values."""

import copy

import pytest

from src.shop_load.odoo.products import price_writes, template_values, variant_plan
from src.shop_load.plan.build_plan import build_plan


@pytest.fixture
def cfg(config):
    c = copy.deepcopy(config)
    c["saleor"].update(warehouse_slug="dc", shipping_zone="India")
    c["odoo"]["warehouse_code"] = "S010"
    return c

@pytest.fixture
def plan(rows, alts, cfg):
    return build_plan(rows, cfg, alts)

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
