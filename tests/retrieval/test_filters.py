"""retrieval/filters.py: validation against the schema, parameterised SQL."""

from src.retrieval.filters import clean_filters, filter_sql

SCHEMA = {"color": {"type": "enum", "rules": {"values": ["black", "red"]}},
          "size": {"type": "enum", "rules": {"values": ["m", "xl"]}},
          "best_for": {"type": "string"},
          "price_inr": {"type": "number_range", "rules": {"operators": ["$eq", "$lt", "$gt", "$gte", "$lte"]}},
          "rating": {"type": "number_range", "rules": {"operators": ["$gte"]}}}

def test_clean_filters_validates_and_warns():
    clean, warns = clean_filters({"color": ["Black", "teal"], "sizes": "XL", "price_inr": {"$lte": 3000, "$x": 1},
                                    "rating": {"$lte": 4}, "best_for": "work", "brand": "x"}, SCHEMA, ["color"])
    assert clean == {"color": ["black"], "size": ["xl"], "price_inr": {"$lte": 3000.0}}
    joined = " ".join(warns)
    for bit in ("'teal'", "'$x'", "rating: unknown operator '$lte'", "'best_for'", "'brand'"):
        assert bit in joined
    assert clean_filters({"price_inr": 3000}, SCHEMA, [])[0] == {}
    assert clean_filters({"price_inr": {"$lte": "3000"}}, SCHEMA, [])[0] == {}

def test_filter_sql_uses_parameters_only():
    conds, params = filter_sql({"color": ["black"], "size": ["m"], "price_inr": {"$gte": 1000.0, "$lte": 3000.0}},
                                 include_out_of_stock=False)
    assert conds[0] == "in_stock"
    assert "(attrs ->> %(c0)s) = ANY(%(f0)s::text[])" in conds and params["c0"] == "color"
    assert "price_inr >= %(f1_0)s" in conds and "price_inr <= %(f1_1)s" in conds
    assert "sizes_in_stock && %(f2)s::text[]" in conds
    conds2, _ = filter_sql({"size": ["m"]}, include_out_of_stock=True)
    assert conds2 == ["sizes && %(f0)s::text[]"]
    for v in params.values():
        assert v in ("color", ["black"], ["m"], 1000.0, 3000.0)
