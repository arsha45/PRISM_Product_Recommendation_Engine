"""Flatten the Livostyle ``products.json`` into one row per SKU (docs/specs/ingestion.md §4).

Only the columns in ``config["output_schema"]`` are produced, in that order.
Paths starting with ``variant.`` read from the current variant; every other path
reads from the product, so product fields repeat on each variant row.
Values are copied as text with their original spelling and case; missing values
stay empty. The only changes are the three transforms below.
"""

from __future__ import annotations

import json
import logging
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any, Callable

import pandas as pd

logger = logging.getLogger(__name__)

VARIANT_PREFIX = "variant."

Transform = Callable[[Any, dict], str]


def load_products(path: str | Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        products = json.load(f)
    if not isinstance(products, list):
        raise ValueError(f"{path}: expected a JSON list of products")
    return products


# --------------------------------------------------------------------------- paths


def resolve_path(path: str, product: dict, variant: dict) -> Any:
    """Read a dotted path such as ``category.name``, ``variant.options.Size`` or
    ``images[].url`` (a list, mapped over its items). Missing keys give ``None``."""
    if path.startswith(VARIANT_PREFIX):
        return _walk(variant, path[len(VARIANT_PREFIX):].split("."))
    return _walk(product, path.split("."))


def _walk(obj: Any, parts: list[str]) -> Any:
    for i, part in enumerate(parts):
        if part.endswith("[]"):
            items = obj.get(part[:-2]) if isinstance(obj, dict) else None
            return [_walk(item, parts[i + 1:]) for item in (items or [])]
        obj = obj.get(part) if isinstance(obj, dict) else None
        if obj is None:
            return None
    return obj


def to_text(value: Any) -> str:
    """Scalar → CSV text. ``None`` → ``""``; numbers use Python's shortest form."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        raise ValueError(f"list/object value needs a transform: {value!r:.80}")
    return str(value)


# ---------------------------------------------------------------------- transforms


def usd_to_inr(value: Any, config: dict) -> str:
    """``ceil(price_usd × fx / 100) × 100 − 1``. Decimal arithmetic avoids float error."""
    if value is None or value == "":
        return ""
    amount = Decimal(str(value)) * Decimal(str(config["fx_usd_inr"])) / 100
    hundreds = amount.to_integral_value(rounding=ROUND_CEILING)
    return str(int(hundreds * 100 - 1))


def join_tags(value: Any, config: dict) -> str:
    drop = set(config.get("drop_tags", []))
    return "; ".join(str(t) for t in (value or []) if t not in drop)


def join_pipe(value: Any, config: dict) -> str:
    return "|".join(str(v) for v in (value or []) if v not in (None, ""))


TRANSFORMS: dict[str, Transform] = {
    "usd_to_inr": usd_to_inr,
    "join_tags": join_tags,
    "join_pipe": join_pipe,
}

# Source used when a column names a transform but no path.
TRANSFORM_DEFAULT_PATH = {"usd_to_inr": "variant.price_usd"}


def validate_output_schema(output_schema: list[dict]) -> None:
    names = [col.get("name") for col in output_schema]
    if len(names) != len(set(names)) or not all(names):
        raise ValueError("output_schema: every column needs a unique name")
    for col in output_schema:
        transform = col.get("transform")
        if transform and transform not in TRANSFORMS:
            raise ValueError(f"output_schema: unknown transform {transform!r} for {col['name']}")
        if not col.get("path") and transform not in TRANSFORM_DEFAULT_PATH:
            raise ValueError(f"output_schema: column {col['name']!r} needs a path")


# ------------------------------------------------------------------------- flatten


def flatten_product(product: dict, config: dict) -> list[dict[str, str]]:
    """One row per variant of ``product``."""
    rows = []
    for variant in product.get("variants") or []:
        row = {}
        for col in config["output_schema"]:
            transform = col.get("transform")
            path = col.get("path") or TRANSFORM_DEFAULT_PATH[transform]
            value = resolve_path(path, product, variant)
            row[col["name"]] = TRANSFORMS[transform](value, config) if transform else to_text(value)
        rows.append(row)
    return rows


def flatten_products(products: list[dict], config: dict) -> pd.DataFrame:
    """All products → one frame, one row per SKU, every column ``str``."""
    validate_output_schema(config["output_schema"])
    columns = [col["name"] for col in config["output_schema"]]
    rows = [row for product in products for row in flatten_product(product, config)]
    df = pd.DataFrame(rows, columns=columns, dtype=str)
    logger.info("Flattened %d products into %d rows x %d columns", len(products), len(df), len(columns))
    empties = {c: int((df[c] == "").sum()) for c in columns}
    logger.debug("Empty cells per column: %s", {c: n for c, n in empties.items() if n})
    return df
