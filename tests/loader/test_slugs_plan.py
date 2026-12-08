import json
from pathlib import Path

import pytest

from src.loader.plan import (COLOR, SIZE, build_plan, check_expected, description_json, load_alts, load_catalog,
                             stats, stock_quantity)
from src.loader.slugs import merge_values, size_sort_key, slugify

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("text,slug", [
    ("Silver", "silver"), ("SILVER", "silver"), ("Light Blue", "light-blue"), ("Black/White", "blackwhite"),
    ("2XL", "2xl"), ("6.5", "65"), ("  Off-White ", "off-white"), ("Tops & Tees", "tops-tees"), ("_x_", "x"),
    ("Café", "cafe"),
])
def test_slugify_matches_django(text, slug):
    assert slugify(text) == slug


def test_merge_most_frequent_then_sorted():
    m = merge_values(["Silver"] * 3 + ["SILVER"] + ["Navy", "NAVY"] + [""])
    assert m.names == {"silver": "Silver", "navy": "NAVY"}  # tie -> first in sorted order ("NAVY" < "Navy")
    assert m.of["SILVER"] == "silver" and m.name_of("SILVER") == "Silver"
    assert m.groups["silver"] == {"SILVER": 1, "Silver": 3}


def test_size_order():
    order = ["XS", "S", "M", "L", "XL"]
    sizes = ["One Size", "10", "m", "6.5", "XS", "4", "L"]
    assert sorted(sizes, key=lambda s: size_sort_key(s, order)) == ["XS", "m", "L", "4", "6.5", "10", "One Size"]


def test_description_json_escapes_and_is_stable():
    j = description_json("A & B <b>\n\nSecond")
    assert json.loads(j) == {"blocks": [{"type": "paragraph", "data": {"text": "A &amp; B &lt;b&gt;"}},
                                        {"type": "paragraph", "data": {"text": "Second"}}]}
    assert "time" not in j and description_json("A & B <b>\n\nSecond") == j


def test_stock_quantity_is_per_sku_and_bounded():
    q = [stock_quantity(f"sku{i}", 20261208, 0.15, 1, 12) for i in range(2000)]
    assert q == [stock_quantity(f"sku{i}", 20261208, 0.15, 1, 12) for i in range(2000)]
    assert all(x == 0 or 1 <= x <= 12 for x in q)
    assert 0.11 < q.count(0) / len(q) < 0.19


def test_build_plan_synthetic(rows, alts, config):
    plan = build_plan(rows, config, alts)
    assert not plan.problems
    p1, p2, p3 = plan.products
    # categories: Clothing, Clothing>Dresses, Shoes, Jewelry, Jewelry>Rings
    assert [c.slug for c in plan.categories] == ["women-clothing", "women-jewelry", "women-shoes",
                                                 "women-clothing-dresses", "women-jewelry-rings"]
    assert plan.categories[3].parent_slug == "women-clothing" and plan.categories[0].parent_slug == "women"
    assert (p1.product_type, p2.product_type, p3.product_type) == ("womens-apparel", "womens-footwear", "womens-accessories")
    # merge: SILVER (2 rows) + Silver (2 rows) -> tie -> "SILVER" sorts first
    assert plan.attributes["w-colour"].merged.names["silver"] == "SILVER"
    # prices
    assert (p1.price_attr, p1.list_price, p1.price_extra) == (SIZE, 1000, {"s": 0, "m": 100, "l": 200})
    assert p2.price_attr is None and p3.price_attr == COLOR and p3.price_extra == {"silver": 0, "gold": 200}
    # sparse grid: Red/L and Gold/XS missing
    assert p1.odoo_prune == [("red", "l")] and p3.odoo_prune == [("gold", "xs")]
    # colour images: "in Blue" -> blue; "in silver" (case-insensitive) -> silver
    assert [i.colour_slug for i in p1.images] == ["blue", None] and p3.images[0].colour_slug == "silver"
    # empty attribute stays unset
    assert p2.attrs["w-material"] is None and p1.attrs["w-material"] == "cotton"
    # sizes: size_order first, then numbers, then the rest
    assert [n for _, n in plan.attributes["w-size"].values] == ["XS", "S", "M", "L", "6.5", "7", "One Size"]
    assert len(set(p.content_hash for p in plan.products)) == 3
    sub = plan.select(["ring-c"])
    assert [p.handle for p in sub.products] == ["ring-c"] and set(sub.stock) == {"s8", "s9", "s10"}
    with pytest.raises(ValueError):
        plan.select(["nope"])


def test_price_neither_attribute_is_a_problem(config):
    from tests.loader.conftest import row
    rows = [row("9", "x", "a", "Red", "S", 1), row("9", "x", "b", "Red", "M", 2),
            row("9", "x", "c", "Blue", "S", 3), row("9", "x", "d", "Blue", "M", 1)]
    assert any("neither" in p for p in build_plan(rows, config).problems)


@pytest.mark.skipif(not (ROOT / "data/processed/catalog.csv").exists(), reason="Phase 1 output not present")
def test_real_catalogue_matches_expected(config):
    plan = build_plan(load_catalog(ROOT / config["catalog"]), config, load_alts(ROOT / config["products_json"]))
    assert not plan.problems
    assert all(ok for _, ok, _ in check_expected(plan, config["expected"])), check_expected(plan, config["expected"])
    pilot = plan.select(config["pilot_handles"])
    assert len(pilot.products) == 9
    spot = plan.by_handle()["openwork-v-neck-slit-cover-up"]
    assert len(spot.colour_slugs) == 3 and {v.size for v in spot.variants} == {"One Size"}
    assert spot.list_price == 2599 and len(spot.images) == 8
    assert stats(plan)["attribute_values"]["w-colour"] == 709
