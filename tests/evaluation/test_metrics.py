"""evaluation/metrics.py: cap, RRF, collapse, NDCG, recall, MRR."""

from __future__ import annotations

import math

from src.evaluation.metrics import cap_per_product, collapse, mrr_at, ndcg_at, recall_capped, rrf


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
