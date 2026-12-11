"""evaluation/model_test.py: the P-1/P-2 model choice rules."""

from __future__ import annotations

from src.evaluation.model_test import choose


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
