"""Catalogue rows → one search entry per product + colour (wp4_index.md §5.1, D-1). PURE.

Saleor data (name after renames, slug, ids, Saleor prices, images) is merged in by ``build``;
the model test needs only the catalogue fields built here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from src.loader.plan import colourway_key

PRODUCT_FIELDS = ["title", "product_type", "category", "material", "fit", "style", "pattern", "length",
                  "silhouette", "season", "closure", "best_for", "care", "tags", "description", "ai_summary",
                  "rating", "review_count", "created_at"]


@dataclass
class Entry:
    doc_id: str
    product_id: str
    handle: str
    colour_name: str
    fields: dict[str, str]                                     # product fields + "color"
    codes: list[str] = field(default_factory=list)            # SKUs
    sizes: list[str] = field(default_factory=list)            # lower case, catalogue order
    prices: dict[str, float] = field(default_factory=dict)    # size -> catalogue price_inr
    colour_count: int = 0
    source: str = "catalog"                                    # 'catalog' or 'shop' (added in Odoo later)

    @property
    def min_price(self) -> float:
        return min(self.prices.values()) if self.prices else float("inf")


def build_entries(rows: list[dict]) -> list[Entry]:
    """Rows of ``catalog.csv`` (one per SKU) → entries, in first-seen order."""
    entries: dict[str, Entry] = {}
    colours: dict[str, set[str]] = {}
    for row in rows:
        key = colourway_key(row["product_id"], row["color"])
        e = entries.get(key)
        if e is None:
            fields = {k: row.get(k, "") for k in PRODUCT_FIELDS} | {"color": row["color"]}
            e = entries[key] = Entry(key, row["product_id"], row["handle"], row["color"], fields)
        size = row["size"].strip().lower()
        e.codes.append(row["sku"])
        if size not in e.sizes:
            e.sizes.append(size)
        if row.get("price_inr"):
            price = float(row["price_inr"])
            e.prices[size] = min(price, e.prices.get(size, price))
        colours.setdefault(row["product_id"], set()).add(row["color"].lower())
    for e in entries.values():
        e.colour_count = len(colours[e.product_id])
    return list(entries.values())
