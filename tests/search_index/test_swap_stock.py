"""Pure parts of ``swap`` and the stock refresh (wp4_index.md §6.1, §6.2)."""

import pytest

from src.search_index.stock import _table, diff_stock
from src.search_index.swap import target_problem

CONFIG = {"model": "embeddinggemma-2", "expected": {"colourways": 6186}}
ROW = {"version": 2, "model": "embeddinggemma-2", "status": "built", "docs": 6186}


def test_diff_stock_changed_missing_unknown():
    changed, missing, unknown = diff_stock({"a": 1, "b": 0, "c": 5}, {"a": 1, "b": 2, "z": 9})
    assert changed == {"b": 2, "c": 0.0}
    assert missing == ["c"] and unknown == ["z"]


def test_table_name_is_validated():
    assert _table("colourway_doc_v12") == "colourway_doc_v12"
    with pytest.raises(ValueError):
        _table("colourway_doc_v1; drop table x")


def test_target_ok_and_refusals():
    assert target_problem(ROW, True, 6186, CONFIG) is None
    assert "no such version" in target_problem(None, False, None, CONFIG)
    assert "not 'built'" in target_problem(ROW | {"status": "failed checks"}, True, 6186, CONFIG)
    assert "missing" in target_problem(ROW, False, None, CONFIG)
    assert "config.json" in target_problem(ROW | {"model": "bge-base"}, True, 6186, CONFIG)
    assert "build recorded 6186" in target_problem(ROW, True, 6000, CONFIG)   # table changed since the build
    assert "build recorded" in target_problem(ROW, True, 0, CONFIG)
    assert target_problem(ROW | {"docs": 6181}, True, 6181, CONFIG) is None   # follows the shop: fewer is fine
