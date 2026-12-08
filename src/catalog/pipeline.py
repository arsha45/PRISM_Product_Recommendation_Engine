"""Phase 1 entry point: flatten → write catalog.csv → attribute schema → checks.

    python3 -m src.catalog.pipeline \\
        --input      data/raw/livostyle/products.json \\
        --config     src/catalog/config/config.json \\
        --output-dir data/processed [--verbose]

Exit code 0 when every check in phase_1.md §6 passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import pandas as pd

from src.catalog.flatten import flatten_products, load_products
from src.catalog.schema_generator import ColumnProfile, generate_schema, schema_to_bytes, write_schema
from src.common.csv_io import read_csv, sha256_bytes, sha256_file, to_csv_bytes, write_csv
from src.common.logger_config import run_timestamp, setup_logging

logger = logging.getLogger("src.catalog.pipeline")  # not __name__: it is "__main__" under -m

CATALOG_FILE = "catalog.csv"
SCHEMA_FILE = "attribute_schema.json"
DEFAULT_LOG_DIR = "logs/catalog"


def load_config(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# -------------------------------------------------------------------------- checks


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


# ---------------------------------------------------------------------------- run


def build_outputs(input_path: Path, config: dict) -> tuple[list[dict], pd.DataFrame, bytes]:
    products = load_products(input_path)
    df = flatten_products(products, config)
    return products, df, to_csv_bytes(df)


def run(
    input_path: str | Path,
    config_path: str | Path,
    output_dir: str | Path,
    log_dir: str | Path = DEFAULT_LOG_DIR,
    verbose: bool = False,
) -> tuple[int, dict]:
    """Run the whole phase. Returns ``(exit_code, run_summary)``."""
    started = time.perf_counter()
    timestamp = run_timestamp()
    log_file = setup_logging(log_dir, prefix="pipeline", verbose=verbose, timestamp=timestamp)
    input_path, config_path, output_dir = Path(input_path), Path(config_path), Path(output_dir)

    config = load_config(config_path)
    expected = config.get("expected", {})
    logger.info("Phase 1 dataset load: %s (source commit %s)", input_path, config["source"]["commit"][:7])
    logger.debug("Log file: %s", log_file)

    # 1. Flatten (+ ₹ price) and write the CSV.
    products, df, csv_bytes = build_outputs(input_path, config)
    catalog_path = output_dir / CATALOG_FILE
    catalog_sha = write_csv(df, catalog_path)
    logger.info("Wrote %s (%d rows)", catalog_path, len(df))

    # 2. Schema from the CSV as written.
    catalog = read_csv(catalog_path)
    schema, profiles = generate_schema(catalog, config["schema"])
    schema_path = output_dir / SCHEMA_FILE
    schema_sha = write_schema(schema, schema_path)
    logger.info("Wrote %s", schema_path)

    def rebuild() -> tuple[bytes, bytes]:
        _, _, again_csv = build_outputs(input_path, config)
        again_schema, _ = generate_schema(read_csv(io.BytesIO(again_csv)), config["schema"])
        return again_csv, schema_to_bytes(again_schema)

    # 3. Checks (§6).
    checks = [
        check_counts(products, catalog, expected),
        check_row_balance(products, catalog),
        check_unique_keys(catalog),
        check_prices(catalog),
        check_required(catalog, expected.get("required_columns", [])),
        check_schema(schema, profiles, expected.get("schema", {})),
        check_repeatable(rebuild, catalog_sha, schema_sha),
        check_spot(catalog, expected["spot_check"]),
    ]
    passed = all(c["passed"] for c in checks)

    schema_columns = {
        col: {"type": spec["type"], "distinct": profiles[col].distinct} for col, spec in schema.items()
    }
    log_schema_table(schema_columns)
    for c in checks:
        logger.info("  [%s] %-16s %s", "PASS" if c["passed"] else "FAIL", c["check"], c["detail"])

    summary = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration_seconds": round(time.perf_counter() - started, 2),
        "source": config["source"],
        "input": {"path": str(input_path), "sha256": sha256_file(input_path)},
        "config": {"path": str(config_path), "sha256": sha256_file(config_path)},
        "fx_usd_inr": config["fx_usd_inr"],
        "products_in": len(products),
        "rows_out": len(catalog),
        "columns_out": list(catalog.columns),
        "outputs": {
            "catalog": {"path": str(catalog_path), "sha256": catalog_sha},
            "schema": {"path": str(schema_path), "sha256": schema_sha},
        },
        "schema_columns": schema_columns,
        "checks": checks,
        "passed": passed,
        "log_file": str(log_file),
    }
    summary_path = Path(log_dir) / f"run_summary_{timestamp}.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logger.info("Run summary: %s", summary_path)
    logger.info("%s in %.1fs", "ALL CHECKS PASSED" if passed else "CHECKS FAILED", summary["duration_seconds"])
    return (0 if passed else 1), summary


def log_schema_table(schema_columns: dict) -> None:
    logger.info("  %-14s %-13s %s", "column", "type", "distinct")
    for col, info in schema_columns.items():
        distinct = "—" if info["type"] == "number_range" else info["distinct"]
        logger.info("  %-14s %-13s %s", col, info["type"], distinct)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 1: products.json → catalog.csv + attribute_schema.json")
    parser.add_argument("--input", default="data/raw/livostyle/products.json")
    parser.add_argument("--config", default="src/catalog/config/config.json")
    parser.add_argument("--output-dir", default="data/processed")
    parser.add_argument("--log-dir", default=DEFAULT_LOG_DIR)
    parser.add_argument("--verbose", action="store_true", help="DEBUG lines on the console too")
    args = parser.parse_args(argv)
    code, _ = run(args.input, args.config, args.output_dir, args.log_dir, args.verbose)
    return code


if __name__ == "__main__":
    sys.exit(main())
