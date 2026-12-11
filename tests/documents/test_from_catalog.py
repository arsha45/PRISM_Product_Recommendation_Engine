"""documents/from_catalog.py: one entry per product + colour."""

from __future__ import annotations

from src.documents.from_catalog import build_entries


def _row(sku, color, size, price, **kw):
    base = {"product_id": "p1", "handle": "h1", "sku": sku, "color": color, "size": size, "price_inr": price,
            "title": "Openwork Cover-Up", "product_type": "Swimwear", "category": "Cover Ups",
            "material": "Polyester, Knit", "description": "Airy knit.", "tags": "beach; boho", "best_for": "Beach",
            "care": "", "ai_summary": "A cover-up."}
    return base | kw

def test_entries_one_per_colour_with_sizes_and_prices():
    rows = [_row("1", "Black", "M", "2599"), _row("2", "Black", "L", "2799"), _row("3", "white", "M", "2599")]
    entries = build_entries(rows)
    assert [e.doc_id for e in entries] == ["p1--black", "p1--white"]
    black = entries[0]
    assert black.codes == ["1", "2"] and black.sizes == ["m", "l"]
    assert black.min_price == 2599 and black.colour_count == 2
