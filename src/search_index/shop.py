"""What the shop holds now: catalogue entries + the Saleor ``women`` listing → the entries the index
should have (D-6 "follow the shop"; decided 2026-12-11: checks follow the shop too). PURE.

- A catalogue SKU that is no longer in the listing (archived in Odoo) leaves its entry; an entry with
  no SKU left is dropped and listed.
- A Saleor SKU that is not in the catalogue (added in Odoo, synced by prism-sync):
  - joins its catalogue entry when the product and colour exist (a new size);
  - otherwise starts a new entry with ``source = 'shop'``. For a catalogue product (a new colour) the
    text fields are copied from the product's catalogue entry; for a new product they come from Saleor
    (P-9): name, description, category and the ``w-*`` attributes. The product type stays empty
    (decided 2026-12-11: Saleor only has the coarse type), and such products are listed.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field, replace

from src.loader.plan import colourway_key
from src.search_index.entries import Entry

COLOUR, SIZE = "w-colour", "w-size"
TAG = re.compile(r"<[^>]+>")


def description_text(raw: str | None) -> str:
    """Saleor's EditorJS JSON (or plain/HTML text) → plain text."""
    if not raw:
        return ""
    try:
        blocks = json.loads(raw).get("blocks") or []
    except (ValueError, AttributeError):
        blocks = [{"data": {"text": raw}}]
    parts: list[str] = []
    for b in blocks:
        data = b.get("data") or {}
        if data.get("text"):
            parts.append(str(data["text"]))
        for item in data.get("items") or []:
            parts.append(item if isinstance(item, str) else str((item or {}).get("content", "")))
    text = html.unescape(TAG.sub(" ", " ".join(parts)))
    return re.sub(r"\s+", " ", text).strip()


def attribute(node: dict, slug: str) -> str:
    """Value names of one attribute on a Saleor product or variant, joined with ', '."""
    for a in node.get("attributes") or []:
        if (a.get("attribute") or {}).get("slug") == slug:
            return ", ".join(v["name"] for v in a.get("values") or [] if v.get("name"))
    return ""


def _price(variant: dict) -> float | None:
    gross = (((variant.get("pricing") or {}).get("price") or {}).get("gross") or {})
    return float(gross["amount"]) if gross.get("amount") is not None else None


def saleor_fields(product: dict, colour: str, attr_columns: list[str]) -> dict[str, str]:
    """Entry fields of a product that is not in the catalogue (P-9)."""
    fields = {"title": product.get("name") or "", "product_type": "",
              "category": ((product.get("category") or {}).get("name") or ""), "color": colour,
              "description": description_text(product.get("description")),
              "ai_summary": "", "best_for": "", "care": "", "tags": ""}
    for col in attr_columns:
        fields[col] = attribute(product, f"w-{col}")
    return fields


@dataclass
class ShopState:
    entries: list[Entry]
    sku_size: dict[str, str]
    archived: list[Entry] = field(default_factory=list)       # catalogue entries with no SKU in the shop
    removed_skus: list[str] = field(default_factory=list)     # catalogue SKUs not in the shop
    added_skus: list[str] = field(default_factory=list)       # shop SKUs not in the catalogue
    skipped: list[str] = field(default_factory=list)          # shop SKUs without colour or size (not indexed)


def shop_state(catalog: list[Entry], catalog_sku_size: dict[str, str], products: list[dict],
               attr_columns: list[str]) -> ShopState:
    in_shop: dict[str, tuple[dict, dict]] = {}
    for p in products:
        for v in p.get("variants") or []:
            if v.get("sku"):
                in_shop[v["sku"]] = (p, v)

    out: dict[str, Entry] = {}
    st = ShopState([], {})
    first_of_product: dict[str, Entry] = {}
    for e in catalog:
        first_of_product.setdefault(e.product_id, e)
        keep = [s for s in e.codes if s in in_shop]
        st.removed_skus += [s for s in e.codes if s not in in_shop]
        if not keep:
            st.archived.append(e)
            continue
        kept_sizes = {catalog_sku_size[s] for s in keep}
        out[e.doc_id] = replace(e, codes=keep, sizes=[z for z in e.sizes if z in kept_sizes],
                                prices={z: p for z, p in e.prices.items() if z in kept_sizes}, fields=dict(e.fields))
        for s in keep:
            st.sku_size[s] = catalog_sku_size[s]

    for sku, (p, v) in in_shop.items():
        if sku in catalog_sku_size:
            continue
        colour, size = attribute(v, COLOUR).strip(), attribute(v, SIZE).strip().lower()
        if not colour or not size:
            st.skipped.append(sku)
            continue
        pid = p.get("externalReference") or p["id"]
        key = colourway_key(pid, colour)
        e = out.get(key)
        if e is None:
            sibling = first_of_product.get(pid)
            fields = dict(sibling.fields, color=colour) if sibling else saleor_fields(p, colour, attr_columns)
            e = out[key] = Entry(key, pid, sibling.handle if sibling else p["slug"], colour, fields, source="shop")
        e.codes.append(sku)
        if size not in e.sizes:
            e.sizes.append(size)
        price = _price(v)
        if price is not None:
            e.prices[size] = min(price, e.prices.get(size, price))
        st.sku_size[sku] = size
        st.added_skus.append(sku)

    colours: dict[str, int] = {}
    for e in out.values():
        colours[e.product_id] = colours.get(e.product_id, 0) + 1
    for e in out.values():
        e.colour_count = colours[e.product_id]
    st.entries = list(out.values())
    return st


def unknown_values(entries: list[Entry], values: dict[str, set[str]], filter_columns: list[str]) -> list[tuple]:
    """(doc_id, column, value) of shop entries whose filter values are not in attribute_schema.json."""
    out = []
    for e in entries:
        if e.source != "shop":
            continue
        for c in filter_columns:
            v = (e.fields.get(c) or "").strip().lower()
            if v and c in values and v not in values[c]:
                out.append((e.doc_id, c, v))
        out += [(e.doc_id, "size", s) for s in e.sizes if "size" in values and s not in values["size"]]
    return out
