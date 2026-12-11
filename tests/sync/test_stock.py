"""sync/stock.py: stock diff and table-name check."""

import pytest

from src.sync.stock import diff_stock, version_table


def test_diff_stock_changed_missing_unknown():
    changed, missing, unknown = diff_stock({"a": 1, "b": 0, "c": 5}, {"a": 1, "b": 2, "z": 9})
    assert changed == {"b": 2, "c": 0.0}
    assert missing == ["c"] and unknown == ["z"]

def test_table_name_is_validated():
    assert version_table("colourway_doc_v12") == "colourway_doc_v12"
    with pytest.raises(ValueError):
        version_table("colourway_doc_v1; drop table x")
