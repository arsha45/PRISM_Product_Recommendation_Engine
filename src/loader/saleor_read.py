"""Read-only views of the women catalogue in Saleor, shared by steps 2, 3 and verify."""

from __future__ import annotations

import json

Q_WOMEN = """query WomenProducts($types: [ID!], $first: Int, $after: String) {
  products(filter: {productTypes: $types}, first: $first, after: $after) {
    pageInfo { hasNextPage endCursor }
    edges { node {
      id slug name externalReference productType { slug } category { slug }
      metadata { key value } privateMetadata { key value }
      channelListings { channel { slug } isPublished visibleInListings isAvailableForPurchase }
      media { id alt }
      variants { id sku name externalReference media { id }
        channelListings { channel { slug } price { amount } } }
    } } } }"""

Q_TYPES = """query WomenTypes($slugs: [String!], $first: Int, $after: String) {
  productTypes(filter: {slugs: $slugs}, first: $first, after: $after) {
    pageInfo { hasNextPage endCursor } edges { node { id slug } } } }"""


def women_type_ids(saleor, config: dict) -> list[str]:
    slugs = [t["slug"] for t in config["saleor"]["product_types"]]
    return [t["id"] for t in saleor.paginate(Q_TYPES, {"slugs": slugs}, ["productTypes"])]


def read_women(saleor, config: dict, page: int = 25) -> dict[str, list[dict]]:
    """externalReference -> product nodes (a list, so duplicates show)."""
    types = women_type_ids(saleor, config)
    out: dict[str, list[dict]] = {}
    if not types:
        return out
    for node in saleor.paginate(Q_WOMEN, {"types": types}, ["products"], page=page):
        out.setdefault(node["externalReference"] or "", []).append(node)
    return out


def private(node: dict, key: str) -> str | None:
    return next((m["value"] for m in node.get("privateMetadata") or [] if m["key"] == key), None)


def media_map(node: dict) -> dict[str, str]:
    raw = private(node, "prism.media")
    return json.loads(raw) if raw else {}


def variant_price(variant: dict, channel: str) -> float | None:
    return next((l["price"]["amount"] for l in variant["channelListings"] if l["channel"]["slug"] == channel), None)
