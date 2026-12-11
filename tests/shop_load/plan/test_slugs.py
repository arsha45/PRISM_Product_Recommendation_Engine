"""shop_load/plan/slugs.py: slugify, value merging, size order."""

import pytest

from src.shop_load.plan.slugs import merge_values, size_sort_key, slugify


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
