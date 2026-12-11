"""WP4 model test: text template, entries, fusion and metrics (pure parts)."""

from __future__ import annotations

import math

from src.search_index.entries import build_entries
from src.search_index.model_test import cap_per_product, choose, collapse, mrr_at, ndcg_at, recall_capped, rrf
from src.search_index.text import content_hash, embed_text, lexical_parts

FIELDS = ["title", "product_type", "category", "color", "ai_summary", "description", "material", "fit", "style",
          "pattern", "length", "silhouette", "season", "closure", "best_for", "care", "tags"]


def _row(sku, color, size, price, **kw):
    base = {"product_id": "p1", "handle": "h1", "sku": sku, "color": color, "size": size, "price_inr": price,
            "title": "Openwork Cover-Up", "product_type": "Swimwear", "category": "Cover Ups",
            "material": "Polyester, Knit", "description": "Airy knit.", "tags": "beach; boho", "best_for": "Beach",
            "care": "", "ai_summary": "A cover-up."}
    return base | kw


def test_embed_text_layout_and_without_description():
    fields = _row("1", "Black", "One Size", "2599")
    text = embed_text(fields, FIELDS)
    assert text.splitlines()[0] == "Openwork Cover-Up"
    assert "Type: Swimwear. Category: Cover Ups. Colour: Black." in text
    assert "Description: Airy knit." in text and "Tags: beach; boho" in text
    assert "Care" not in text                                   # empty fields left out
    without = embed_text(fields, [f for f in FIELDS if f != "description"])
    assert "Description" not in without and "Summary: A cover-up." in without


def test_hash_changes_with_model_template_and_text():
    h = content_hash(1, "bge-base", "x")
    assert h != content_hash(2, "bge-base", "x") != content_hash(1, "qwen3-0.6b", "x")
    assert h == content_hash(1, "bge-base", "x")


def test_lexical_parts():
    parts = lexical_parts(_row("1", "Black", "M", "1"), {"A": ["title", "product_type"], "B": ["color", "tags"]})
    assert parts == {"A": "Openwork Cover-Up Swimwear", "B": "Black beach; boho"}


def test_entries_one_per_colour_with_sizes_and_prices():
    rows = [_row("1", "Black", "M", "2599"), _row("2", "Black", "L", "2799"), _row("3", "white", "M", "2599")]
    entries = build_entries(rows)
    assert [e.doc_id for e in entries] == ["p1--black", "p1--white"]
    black = entries[0]
    assert black.codes == ["1", "2"] and black.sizes == ["m", "l"]
    assert black.min_price == 2599 and black.colour_count == 2


def test_cap_rrf_collapse():
    dp = {"a1": "A", "a2": "A", "a3": "A", "b1": "B"}
    assert cap_per_product(["a1", "a2", "a3", "b1"], dp, 2) == ["a1", "a2", "b1"]
    fused = rrf([["a1", "b1"], ["b1"]], k=60)
    assert fused[0][0] == "b1" and math.isclose(fused[0][1], 1 / 62 + 1 / 61)
    assert collapse(["a2", "b1", "a1"], dp) == ["A", "B"]


def test_metrics():
    grades = {"A": 2, "B": 1}
    assert ndcg_at(["A", "B"], grades) == 1.0
    assert 0 < ndcg_at(["B", "A"], grades) < 1
    assert ndcg_at(["X"], grades) == 0.0
    assert mrr_at(["B", "X", "A"], grades) == 1 / 3                  # first grade-2 hit
    big = {str(i): 1 for i in range(200)}
    assert recall_capped([str(i) for i in range(50)], big) == 1.0     # capped at min(50, 200)
    assert recall_capped(["A"], grades) == 0.5


def test_choose_rules():
    speed = {"fast": 10, "slow": 60, "tooslow": 300}
    res = {"fast/with": 0.50, "fast/without": 0.51, "slow/with": 0.515, "tooslow/with": 0.9}
    best, why = choose(res, speed)
    assert best == "fast/with"                                       # +0.015 is not enough; tooslow not eligible
    res["slow/with"] = 0.53
    assert choose(res, speed)[0] == "slow/with"
    res["fast/without"] = 0.53
    assert choose({"fast/with": 0.50, "fast/without": 0.53}, speed)[0] == "fast/without"   # P-2
    same = {"g": "x", "gt": "x"}
    assert choose({"g/with": 0.50, "gt/with": 0.505}, {"g": 20, "gt": 20}, same_model=same)[0] == "gt/with"


def test_memory_guard_pauses_then_stops():
    import pytest
    from src.search_index.embedder import LowMemory, wait_for_memory
    readings = iter([1.0, 1.5, 3.0])
    slept = []
    wait_for_memory(2.5, 60, 5, available=lambda: next(readings), sleep=slept.append)
    assert slept == [60, 60]                                   # paused twice, then enough RAM
    with pytest.raises(LowMemory, match="stopped safely"):
        wait_for_memory(2.5, 60, 2, available=lambda: 1.0, sleep=lambda s: None)
