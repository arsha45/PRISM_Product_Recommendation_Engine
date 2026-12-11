"""evaluation/seed_queries.py: test-query rules → graded correct products."""

from __future__ import annotations

from src.evaluation.seed_queries import Colourway, check_families, matches, passes_filters, resolve


def cw(pid, colour, *, sizes=("m",), prices=(3000,), **fields):
    base = {"category": "Dresses", "length": "Midi", "material": "Polyester, Satin", "best_for": "Beach, Vacation",
            "tags": "", "ai_summary": "", "description": ""}
    return Colourway(pid, f"h-{pid}", fields.pop("title", f"Dress {pid}"), colour, base | fields,
                     set(sizes), list(prices))

FAM = {"red": ["red", "scarlet"], "red_near": ["burgundy"]}

def test_exact_and_substring_and_multi_value_fields():
    c = cw("1", "Red")
    assert matches({"category": ["dresses"], "material": ["satin"]}, c, FAM)       # comma-split, case-insensitive
    assert not matches({"material": ["sat"]}, c, FAM)                               # exact token only
    assert matches({"material~": ["sat"]}, c, FAM)                                  # substring
    assert matches({"best_for~": ["vacation"]}, c, FAM)

def test_colour_family_any_of_all_of_not():
    c = cw("1", "Scarlet", title="Satin Slip Dress")
    assert matches({"color_family": ["red"]}, c, FAM)
    assert not matches({"color_family": ["red_near"]}, c, FAM)
    assert matches({"any_of": [{"length": ["maxi"]}, {"title~": ["slip"]}]}, c, FAM)
    assert not matches({"all_of": [{"length": ["maxi"]}, {"title~": ["slip"]}]}, c, FAM)
    assert not matches({"not": {"title~": ["slip"]}}, c, FAM)

def test_filters_price_and_size_spellings():
    c = cw("1", "Black", sizes=("2xl", "l"), prices=(2999, 3299))
    assert passes_filters({"price_inr": {"$lte": 3000}}, c)        # lowest price of the colourway
    assert not passes_filters({"price_inr": {"$lte": 2500}}, c)
    assert passes_filters({"sizes": ["XXL", "2XL"]}, c)
    assert not passes_filters({"sizes": ["xs"]}, c)

def test_product_grade_is_best_colourway_and_filters_are_hard():
    colourways = [cw("1", "Burgundy"), cw("1", "Red"),                  # same product: grade 2 wins
                  cw("2", "Burgundy"),                                  # close only
                  cw("3", "Red", prices=(9000,)),                       # filtered out by price
                  cw("4", "Blue")]
    q = {"rule_2": {"color_family": ["red"]}, "rule_1": {"color_family": ["red_near"]},
         "filters": {"price_inr": {"$lte": 5000}}}
    assert resolve(q, colourways, FAM) == {"1": 2, "2": 1}

def test_no_match_query_and_family_typos():
    assert resolve({"rule_2": None}, [cw("1", "Red")], FAM) == {}
    assert check_families(FAM, [cw("1", "Red")]) == ["red: scarlet", "red_near: burgundy"]
