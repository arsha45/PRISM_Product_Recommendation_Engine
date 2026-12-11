"""Search rows → one card per product, and the console view of cards. PURE."""

from __future__ import annotations

from src.retrieval.search import Result


def collapse(rows: list[dict]) -> list[dict]:
    """Entries (best first) → one card per product: the best colour, plus the other matched colours. PURE."""
    cards: dict[str, dict] = {}
    for r in rows:
        card = cards.get(r["product_id"])
        if card is None:
            cards[r["product_id"]] = dict(r, matched_colours=[r["colour_name"]])
        elif r["colour_name"] not in card["matched_colours"]:
            card["matched_colours"].append(r["colour_name"])
    return list(cards.values())


def format_cards(text: str, res: Result, cards: list[dict], mode: str) -> list[str]:
    """PURE. Console lines for one query."""
    left = "no filters" if res.filtered is None else f"{res.filtered:,} entries after filters"
    head = (f"\"{text}\"  ({'SKU lookup' if res.scan == 'sku' else mode}, {left}"
            + (f", {res.scan} scan" if res.scan not in ("sku", "-") else "")
            + f", SQL {res.sql_ms:.0f} ms" + (f", embed {res.embed_ms:.0f} ms" if res.embed_ms else "") + ")")
    if not cards:
        return [head, "   no results"]
    rank = lambda v: "-" if v is None else str(v)   # noqa: E731
    lines = [head, f"  {'#':>2}  {'Product':<46} {'Colour':<14} {'From':>8}  {'Sizes in stock':<22} "
                   f"{'+col':>4} {'dense':>5} {'kw':>4} {'name':>4} {'RRF':>7}"]
    for i, c in enumerate(cards, start=1):
        sizes = " ".join(c["sizes_in_stock"] or []) or "out of stock"
        colour = c["colour_name"] + (f" +{len(c['matched_colours']) - 1}" if len(c.get("matched_colours", [])) > 1 else "")
        lines.append(f"  {i:>2}  {c['name'][:46]:<46} {colour[:14]:<14} {float(c['price_inr']):>8,.0f}  "
                     f"{sizes[:22]:<22} {max(0, (c['colour_count'] or 1) - 1):>4} {rank(c['dense_rank']):>5} "
                     f"{rank(c['keyword_rank']):>4} {rank(c['name_rank']):>4} {float(c['rrf']):>7.4f}")
    return lines
