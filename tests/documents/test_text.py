"""documents/text.py: embedded text, keyword parts, content hash."""

from __future__ import annotations

from src.documents.text import content_hash, embed_text, lexical_parts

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
