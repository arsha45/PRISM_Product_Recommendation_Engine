"""retrieval/cards.py: one card per product, console format."""

from src.retrieval.cards import collapse, format_cards
from src.retrieval.search import CARD_COLUMNS, SKU, Result


def test_collapse_and_format():
    rows = [dict(zip(CARD_COLUMNS, r)) for r in [
        ("a--black", "a", "Midi Dress", "Black", 2599, ["s", "m"], 3, "s", "/i", True, 1, 2, None, 0.033),
        ("b--red", "b", "Wrap Dress", "Red", 1999, [], 1, "s", "/i", False, 2, None, None, 0.016),
        ("a--white", "a", "Midi Dress", "White", 2599, ["l"], 3, "s", "/i", True, 3, 1, None, 0.032)]]
    cards = collapse(rows)
    assert [c["product_id"] for c in cards] == ["a", "b"] and cards[0]["matched_colours"] == ["Black", "White"]
    lines = format_cards("midi dress", Result(rows, 5900, "hnsw", 12.0, 70.0), cards, "hybrid")
    assert "hnsw scan" in lines[0] and "embed 70 ms" in lines[0]
    assert "Black +1" in lines[2] and "out of stock" in lines[3]
    assert format_cards("x", Result([], 0, "-", 1.0), [], "lexical")[1].strip() == "no results"
    assert SKU.fullmatch("100100477831242") and not SKU.fullmatch("10010047783124")
