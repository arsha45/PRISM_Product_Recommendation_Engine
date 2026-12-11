"""Saleor reads through the public GraphQL API, without a token (docs/specs/search_index.md §6.3, D-10).

The client never sends an ``Authorization`` header: the women channel is public, the way the
storefront reads it.
"""

from __future__ import annotations

import logging
import time

import requests

logger = logging.getLogger(__name__)


class SaleorPublic:
    def __init__(self, url: str, *, timeout: int = 60, retries: int = 3, session=None):
        self.url, self.timeout, self.retries = url, timeout, retries
        self.session = session or requests.Session()

    def execute(self, query: str, variables: dict | None = None) -> dict:
        last: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                started = time.monotonic()
                resp = self.session.post(self.url, json={"query": query, "variables": variables or {}},
                                         headers={"Content-Type": "application/json"}, timeout=self.timeout)
                resp.raise_for_status()
                body = resp.json()
                logger.debug("saleor query %.2fs", time.monotonic() - started)
                if body.get("errors"):
                    raise RuntimeError(f"Saleor errors: {body['errors']}")
                return body["data"]
            except (requests.RequestException, ValueError) as exc:
                last = exc
                logger.debug("saleor attempt %d failed: %s", attempt, exc)
                time.sleep(2 * attempt)
        raise RuntimeError(f"Saleor unreachable after {self.retries} attempts: {last}")

    def product_count(self, channel: str) -> int:
        data = self.execute("query Count($c: String!) { products(first: 1, channel: $c) { totalCount } }",
                            {"c": channel})
        return data["products"]["totalCount"]

    PRODUCTS_QUERY = """
    query Products($c: String!, $n: Int!, $after: String) {
      products(channel: $c, first: $n, after: $after) {
        pageInfo { hasNextPage endCursor }
        edges { node {
          id name slug created updatedAt externalReference description
          productType { name } category { name }
          attributes { attribute { slug } values { name } }
          media { id sortOrder }
          variants { id sku media { id } attributes { attribute { slug } values { name } }
                     pricing { price { gross { amount currency } } } }
        } }
      }
    }"""

    def products(self, channel: str, page_size: int = 50):
        """Every product of the channel, page by page (public data only)."""
        after = None
        while True:
            data = self.execute(self.PRODUCTS_QUERY, {"c": channel, "n": page_size, "after": after})["products"]
            for edge in data["edges"]:
                yield edge["node"]
            if not data["pageInfo"]["hasNextPage"]:
                return
            after = data["pageInfo"]["endCursor"]
