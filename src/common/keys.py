"""Keys shared by every stage."""

from __future__ import annotations


def colourway_key(product_id: str, color: str) -> str:
    return f"{product_id}--{color.lower()}"
