"""One search entry: a product in one colour (docs/specs/search_index.md §5.1, D-1).

Built from the catalogue (``from_catalog.py``) or from the shop (``from_shop.py``).
"""

from __future__ import annotations

from dataclasses import dataclass, field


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


