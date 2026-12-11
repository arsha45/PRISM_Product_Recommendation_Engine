"""The checks at the end of every ingestion run (docs/specs/ingestion.md §6). PURE: each returns
``{"check", "passed", "detail"}``."""

from __future__ import annotations

from typing import Callable

import pandas as pd

from src.common.files import sha256_bytes
from src.ingestion.attribute_schema import ColumnProfile


def _check(name: str, passed: bool, detail: str) -> dict:
    return {"check": name, "passed": bool(passed), "detail": detail}


def check_counts(products: list[dict], df: pd.DataFrame, expected: dict) -> dict:
    want_p, want_r = expected.get("products"), expected.get("rows")
    ok = len(products) == want_p and len(df) == want_r
    return _check("counts", ok, f"products {len(products)} (expected {want_p}), rows {len(df)} (expected {want_r})")


def check_row_balance(products: list[dict], df: pd.DataFrame) -> dict:
    variants = sum(len(p.get("variants") or []) for p in products)
    return _check("row_balance", variants == len(df), f"rows {len(df)}, variants in input {variants}")


def check_unique_keys(df: pd.DataFrame) -> dict:
    dup_sku = int(df["sku"].duplicated().sum())
    dup_key = int(df.duplicated(subset=["product_id", "color", "size"]).sum())
    return _check(
        "unique_keys",
        dup_sku == 0 and dup_key == 0,
        f"duplicate sku {dup_sku}, duplicate (product_id, color, size) {dup_key}",
    )


def check_prices(df: pd.DataFrame) -> dict:
    prices = pd.to_numeric(df["price_inr"], errors="coerce")
    bad = int(((prices.isna()) | (prices <= 0) | (~df["price_inr"].str.endswith("99"))).sum())
    detail = f"rows failing {bad}; range ₹{prices.min():.0f}–₹{prices.max():.0f}" if prices.notna().any() else "no prices"
    return _check("prices", bad == 0, detail)


def check_required(df: pd.DataFrame, columns: list[str]) -> dict:
    missing = {c: "column missing" for c in columns if c not in df.columns}
    empty = {c: int((df[c].str.strip() == "").sum()) for c in columns if c in df.columns}
    empty = {c: n for c, n in empty.items() if n}
    return _check("required_fields", not missing and not empty, f"empty {empty or 'none'}; {missing or ''}".rstrip("; "))


def check_schema(schema: dict, profiles: dict[str, ColumnProfile], expected: dict) -> dict:
    problems = []
    for column, want in expected.items():
        got = schema.get(column)
        if got is None:
            problems.append(f"{column}: missing")
            continue
        if got["type"] != want["type"]:
            problems.append(f"{column}: type {got['type']} (expected {want['type']})")
        if "distinct" in want and profiles[column].distinct != want["distinct"]:
            problems.append(f"{column}: {profiles[column].distinct} distinct (expected {want['distinct']})")
    extra = sorted(set(schema) - set(expected))
    if extra:
        problems.append(f"unexpected columns {extra}")
    return _check("schema", not problems, "; ".join(problems) or f"{len(schema)} columns match")


def check_repeatable(rebuild: Callable[[], tuple[bytes, bytes]], catalog_sha: str, schema_sha: str) -> dict:
    csv_bytes, schema_bytes = rebuild()
    again_csv, again_schema = sha256_bytes(csv_bytes), sha256_bytes(schema_bytes)
    ok = again_csv == catalog_sha and again_schema == schema_sha
    return _check("repeatable", ok, f"catalog {again_csv[:12]} vs {catalog_sha[:12]}, schema {again_schema[:12]} vs {schema_sha[:12]}")


def check_spot(df: pd.DataFrame, spot: dict) -> dict:
    rows = df[df["handle"] == spot["handle"]]
    if rows.empty:
        return _check("spot_check", False, f"{spot['handle']} not found")
    colours = rows["color"].nunique()
    sizes = sorted(rows["size"].unique())
    usd, inr = sorted(rows["price_usd"].unique()), sorted(rows["price_inr"].unique())
    ok = (
        colours == spot["colourways"]
        and sizes == sorted(spot["sizes"])
        and usd == [spot["price_usd"]]
        and inr == [spot["price_inr"]]
    )
    return _check("spot_check", ok, f"{spot['handle']}: {colours} colourways, sizes {sizes}, ${'/'.join(usd)} → ₹{'/'.join(inr)}")
