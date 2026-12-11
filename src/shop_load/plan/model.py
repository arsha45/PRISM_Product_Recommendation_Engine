"""What the shop load creates: categories, attributes, products, variants, images (docs/specs/shop_load.md §4–§6).

Plain data classes. ``build_plan.py`` fills them from the catalogue; the Saleor and Odoo steps read them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from src.shop_load.plan.slugs import MergedValues

COLOR, SIZE = "color", "size"


@dataclass
class Category:
    path: tuple[str, ...]          # below the Women root, e.g. ("Clothing", "Swimwear")
    name: str
    slug: str
    parent_slug: str               # the root slug for level 1


@dataclass
class Attribute:
    slug: str
    name: str
    column: str
    kind: str                      # "variant" | "product"
    values: list[tuple[str, str]]  # (slug, name) in Saleor/Odoo order
    merged: MergedValues


@dataclass
class Variant:
    sku: str
    color: str                     # as written in the catalogue
    size: str
    colour_slug: str
    size_slug: str
    price: int

    @property
    def name(self) -> str:
        return f"{self.color} / {self.size}"


@dataclass
class Image:
    url: str
    alt: str
    colour_slug: str | None        # set when the alt text ends with " in <colour>" (§5.3)


@dataclass
class Product:
    product_id: str
    handle: str
    title: str
    description: str
    description_json: str
    category_path: tuple[str, ...]
    category_slug: str
    product_type: str
    attrs: dict[str, str | None]   # product attribute slug -> value slug (None: unset)
    variants: list[Variant]
    images: list[Image]
    source_url: str
    list_price: int
    price_attr: str | None         # COLOR | SIZE | None
    price_extra: dict[str, int]    # value slug of price_attr -> extra over list_price
    odoo_prune: list[tuple[str, str]]  # (colour_slug, size_slug) Odoo creates but the catalogue lacks
    content_hash: str = ""

    @property
    def colour_slugs(self) -> list[str]:
        return list(dict.fromkeys(v.colour_slug for v in self.variants))

    @property
    def size_slugs(self) -> list[str]:
        return list(dict.fromkeys(v.size_slug for v in self.variants))


@dataclass
class Plan:
    categories: list[Category]
    attributes: dict[str, Attribute]
    products: list[Product]
    stock: dict[str, int]
    problems: list[str] = field(default_factory=list)

    @property
    def variants(self) -> list[Variant]:
        return [v for p in self.products for v in p.variants]

    def by_handle(self) -> dict[str, Product]:
        return {p.handle: p for p in self.products}

    def select(self, handles: list[str] | None = None, limit: int | None = None) -> "Plan":
        """A plan for some products only (pilot, --handles, --limit). Categories and
        attributes stay complete: setup is always done in full."""
        products = self.products
        if handles is not None:
            known = self.by_handle()
            missing = [h for h in handles if h not in known]
            if missing:
                raise ValueError(f"handles not in the catalogue: {', '.join(missing)}")
            wanted = set(handles)
            products = [p for p in products if p.handle in wanted]
        if limit is not None:
            products = products[:limit]
        skus = {v.sku for p in products for v in p.variants}
        return Plan(self.categories, self.attributes, products,
                    {s: q for s, q in self.stock.items() if s in skus}, list(self.problems))
