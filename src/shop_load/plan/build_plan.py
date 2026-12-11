"""PURE: catalogue rows -> the plan of everything the shop load creates (docs/specs/shop_load.md §4–§6).

No I/O except the two small loaders at the bottom (catalogue CSV, image alt text).
The same plan drives Saleor and Odoo, so both show the same value names, prices and
categories.
"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import random
import re
from collections import defaultdict
from pathlib import Path

from src.common.keys import colourway_key
from src.shop_load.plan.model import COLOR, SIZE, Attribute, Category, Image, Plan, Product, Variant
from src.shop_load.plan.slugs import merge_values, size_sort_key, slugify


def description_json(text: str) -> str:
    """EditorJS JSON: one paragraph block per blank-line-separated paragraph, no ``time``."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    blocks = [{"type": "paragraph", "data": {"text": html.escape(p, quote=False)}} for p in paragraphs]
    return json.dumps({"blocks": blocks}, ensure_ascii=False, separators=(",", ":"))


def stock_quantity(sku: str, seed: int, zero_share: float, min_qty: int, max_qty: int) -> int:
    """§6.4: independent of run order."""
    rng = random.Random(f"{seed}:{sku}")
    return 0 if rng.random() < zero_share else rng.randint(min_qty, max_qty)


def category_slug(root_slug: str, path: tuple[str, ...]) -> str:
    return root_slug + "-" + "-".join(slugify(p) for p in path)


def _content_hash(p: Product, channel_slug: str, source_commit: str) -> str:
    """What Saleor shows for the product; slug decisions (-w) are not part of it."""
    body = {
        "title": p.title, "handle": p.handle, "description": p.description_json,
        "category": p.category_slug, "product_type": p.product_type, "attrs": p.attrs,
        "source_url": p.source_url, "source_commit": source_commit, "channel": channel_slug,
        "variants": [[v.sku, v.name, v.colour_slug, v.size_slug, v.price] for v in p.variants],
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _price_attr(variants: list[Variant]) -> tuple[str | None, bool]:
    """The attribute whose value alone decides the price; (None, True) when the price is
    flat, (None, False) when neither attribute decides it."""
    if len({v.price for v in variants}) == 1:
        return None, True
    for attr, key in ((SIZE, "size_slug"), (COLOR, "colour_slug")):
        prices: dict[str, set[int]] = defaultdict(set)
        for v in variants:
            prices[getattr(v, key)].add(v.price)
        if all(len(s) == 1 for s in prices.values()):
            return attr, True
    return None, False


def _match_colour(alt: str, colours: dict[str, str]) -> str | None:
    """colours: spelling -> slug. Longest colour that ends the alt text as ' in <colour>'."""
    low = alt.lower()
    hits = [c for c in colours if low.endswith(" in " + c.lower())]
    return colours[max(hits, key=len)] if hits else None


# ------------------------------------------------------------------ build


def build_plan(rows: list[dict], config: dict, alts: dict[tuple[str, str], str] | None = None) -> Plan:
    alts = alts or {}
    sal, stock_cfg = config["saleor"], config["stock"]
    root_slug = sal["category_root"]["slug"]
    prefix = sal["category_source_prefix"]
    problems: list[str] = []

    # attributes and the merge rule (§4.3)
    attributes: dict[str, Attribute] = {}
    for kind, specs in (("variant", sal["variant_attributes"]), ("product", sal["product_attributes"])):
        for spec in specs:
            merged = merge_values(r[spec["column"]] for r in rows)
            values = sorted(merged.names.items(), key=lambda kv: kv[0])
            if spec["column"] == SIZE:
                values = sorted(merged.names.items(), key=lambda kv: size_sort_key(kv[1], sal["size_order"]))
            for slug, name in values:
                if not slug:
                    problems.append(f"{spec['slug']}: value {name!r} has an empty slug")
                if not name.isascii():
                    problems.append(f"{spec['slug']}: value {name!r} is not ASCII (slug may differ from Saleor's)")
            attributes[spec["slug"]] = Attribute(spec["slug"], spec["name"], spec["column"], kind, values, merged)
    col_attr = {a.column: a for a in attributes.values()}

    # products, in catalogue order
    grouped: dict[str, list[dict]] = {}
    for r in rows:
        grouped.setdefault(r["product_id"], []).append(r)

    nodes: dict[tuple[str, ...], Category] = {}
    products: list[Product] = []
    for pid, prow in grouped.items():
        first = prow[0]
        full = [s.strip() for s in first["category_path"].split(">")]
        if full[0] != prefix:
            problems.append(f"{first['handle']}: category path {first['category_path']!r} is not under {prefix!r}")
            continue
        path = tuple(full[1:])
        for depth in range(1, len(path) + 1):
            sub = path[:depth]
            if sub not in nodes:
                parent = category_slug(root_slug, sub[:-1]) if depth > 1 else root_slug
                nodes[sub] = Category(sub, sub[-1], category_slug(root_slug, sub), parent)

        ptype = next(t["slug"] for t in sal["product_types"] if path[0] in t["level2"] or "*" in t["level2"])

        variants = [
            Variant(r["sku"], r[COLOR], r[SIZE], col_attr[COLOR].merged.of[r[COLOR]],
                    col_attr[SIZE].merged.of[r[SIZE]], int(r["price_inr"]))
            for r in prow
        ]
        combos = [(v.colour_slug, v.size_slug) for v in variants]
        if len(set(combos)) != len(combos):
            problems.append(f"{first['handle']}: two variants share a colour/size after merging")

        attrs = {}
        for spec in sal["product_attributes"]:
            text = first[spec["column"]]
            attrs[spec["slug"]] = attributes[spec["slug"]].merged.of[text] if text else None

        colours = {v.color: v.colour_slug for v in variants}
        urls = [u for u in first["image_urls"].split("|") if u]
        images = []
        for url in urls:
            alt = alts.get((pid, url), "")
            images.append(Image(url, alt, _match_colour(alt, colours) if alt else None))

        list_price = min(v.price for v in variants)
        price_attr, ok = _price_attr(variants)
        if not ok:
            problems.append(f"{first['handle']}: price depends on neither size nor colour alone")
        extra = {}
        if price_attr:
            key = "size_slug" if price_attr == SIZE else "colour_slug"
            extra = {getattr(v, key): v.price - list_price for v in variants}

        have = set(combos)
        colour_slugs = list(dict.fromkeys(v.colour_slug for v in variants))
        size_slugs = list(dict.fromkeys(v.size_slug for v in variants))
        prune = [(c, s) for c in colour_slugs for s in size_slugs if (c, s) not in have]

        products.append(Product(
            product_id=pid, handle=first["handle"], title=first["title"],
            description=first["description"], description_json=description_json(first["description"]),
            category_path=path, category_slug=category_slug(root_slug, path), product_type=ptype,
            attrs=attrs, variants=variants, images=images, source_url=first["source_url"],
            list_price=list_price, price_attr=price_attr, price_extra=extra, odoo_prune=prune,
        ))

    for p in products:
        p.content_hash = _content_hash(p, sal["channel"]["slug"], config["source_commit"])

    categories = sorted(nodes.values(), key=lambda c: (len(c.path), c.path))
    slugs = [c.slug for c in categories]
    if len(set(slugs)) != len(slugs):
        problems.append("two category paths give the same slug")

    stock = {v.sku: stock_quantity(v.sku, stock_cfg["seed"], stock_cfg["zero_share"],
                                   stock_cfg["min_qty"], stock_cfg["max_qty"])
             for p in products for v in p.variants}
    return Plan(categories, attributes, products, stock, problems)


def stats(plan: Plan) -> dict:
    """The facts docs/specs/shop_load.md §1.1 / config ``expected`` are checked against."""
    variants = plan.variants
    return {
        "products": len(plan.products),
        "variants": len(variants),
        "colourways": len({colourway_key(p.product_id, v.color) for p in plan.products for v in p.variants}),
        "images": sum(len(p.images) for p in plan.products),
        "category_nodes": len(plan.categories),
        "zero_stock_skus": sum(1 for q in plan.stock.values() if q == 0),
        "odoo_pruned_combinations": sum(len(p.odoo_prune) for p in plan.products),
        "colour_images": sum(1 for p in plan.products for i in p.images if i.colour_slug),
        "price_by_size": sum(1 for p in plan.products if p.price_attr == SIZE),
        "price_by_colour": sum(1 for p in plan.products if p.price_attr == COLOR),
        "attribute_values": {s: len(a.values) for s, a in plan.attributes.items()},
    }


def check_expected(plan: Plan, expected: dict) -> list[tuple[str, bool, str]]:
    got = stats(plan)
    out = []
    for key, want in expected.items():
        have = got.get(key)
        if isinstance(want, dict):
            bad = {k: (have.get(k), v) for k, v in want.items() if have.get(k) != v}
            out.append((key, not bad, "all match" if not bad else f"differ (got, expected): {bad}"))
        else:
            out.append((key, have == want, f"{have} (expected {want})"))
    return out


# ------------------------------------------------------------------ inputs


def load_catalog(path: str | Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load_alts(path: str | Path) -> dict[tuple[str, str], str]:
    """(product_id, image url) -> alt text from products.json."""
    with open(path, encoding="utf-8") as f:
        products = json.load(f)
    return {(str(p["id"]), img["url"]): (img.get("alt") or "")
            for p in products for img in (p.get("images") or []) if img.get("url")}
