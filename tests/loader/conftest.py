"""Shared fixtures: the loader config and a tiny synthetic catalogue."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "src/loader/config/config.json"


@pytest.fixture(scope="session")
def config() -> dict:
    return json.loads(CONFIG.read_text())


def row(pid, handle, sku, color, size, price, *, path="Apparel & Accessories > Clothing > Dresses",
        urls="https://x/a.jpg|https://x/b.jpg", material="Cotton", **extra):
    base = {"product_id": pid, "handle": handle, "sku": sku, "title": handle.title(), "description": "Nice & soft",
            "category_path": path, "color": color, "size": size, "price_inr": str(price), "material": material,
            "fit": "", "style": "", "pattern": "", "length": "", "silhouette": "", "season": "", "closure": "",
            "image_urls": urls, "source_url": f"https://livostyle.com/products/{handle}"}
    base.update(extra)
    return base


@pytest.fixture
def rows() -> list[dict]:
    return [
        # p1: price by size, sparse grid (Red/L missing), upper-case colour spelling
        row("1", "dress-a", "s1", "Red", "S", 1000), row("1", "dress-a", "s2", "Red", "M", 1100),
        row("1", "dress-a", "s3", "Blue", "S", 1000), row("1", "dress-a", "s4", "Blue", "M", 1100),
        row("1", "dress-a", "s5", "Blue", "L", 1200),
        # p2: flat price, SILVER spelling, shoes (2-level path)
        row("2", "pump-b", "s6", "SILVER", "7", 2000, path="Apparel & Accessories > Shoes", material=""),
        row("2", "pump-b", "s7", "SILVER", "6.5", 2000, path="Apparel & Accessories > Shoes", material=""),
        # p3: price by colour, accessories
        row("3", "ring-c", "s8", "Silver", "One Size", 500, path="Apparel & Accessories > Jewelry > Rings"),
        row("3", "ring-c", "s9", "Gold", "One Size", 700, path="Apparel & Accessories > Jewelry > Rings"),
        row("3", "ring-c", "s10", "Silver", "XS", 500, path="Apparel & Accessories > Jewelry > Rings"),
    ]


@pytest.fixture
def alts() -> dict:
    return {("1", "https://x/a.jpg"): "Dress A in Blue", ("1", "https://x/b.jpg"): "Dress A detail",
            ("3", "https://x/a.jpg"): "Ring in silver"}
