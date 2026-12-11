"""vectordb/swap.py: which versions may go live."""

from src.vectordb.swap import target_problem

CONFIG = {"model": "embeddinggemma-2", "expected": {"colourways": 6186}}

ROW = {"version": 2, "model": "embeddinggemma-2", "status": "built", "docs": 6186}

def test_target_ok_and_refusals():
    assert target_problem(ROW, True, 6186, CONFIG) is None
    assert "no such version" in target_problem(None, False, None, CONFIG)
    assert "not 'built'" in target_problem(ROW | {"status": "failed checks"}, True, 6186, CONFIG)
    assert "missing" in target_problem(ROW, False, None, CONFIG)
    assert "config.json" in target_problem(ROW | {"model": "bge-base"}, True, 6186, CONFIG)
    assert "build recorded 6186" in target_problem(ROW, True, 6000, CONFIG)   # table changed since the build
    assert "build recorded" in target_problem(ROW, True, 0, CONFIG)
    assert target_problem(ROW | {"docs": 6181}, True, 6181, CONFIG) is None   # follows the shop: fewer is fine
