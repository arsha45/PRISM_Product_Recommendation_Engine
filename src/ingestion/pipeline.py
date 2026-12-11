"""Ingestion run: flatten → write catalog.csv → attribute schema → checks (docs/specs/ingestion.md).

Started by ``python main.py ingestion`` (``src/cli/ingestion.py``). Exit code 0 when every check in
docs/specs/ingestion.md §6 passes, 1 otherwise.
"""

from __future__ import annotations

import io
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from src.common.files import read_csv, sha256_file, to_csv_bytes, write_csv
from src.common.logging_setup import run_timestamp, setup_logging
from src.ingestion.attribute_schema import generate_schema, schema_to_bytes, write_schema
from src.ingestion.checks import (check_counts, check_prices, check_repeatable, check_required, check_row_balance,
                                  check_schema, check_spot, check_unique_keys)
from src.ingestion.flatten import flatten_products, load_products

logger = logging.getLogger(__name__)

CATALOG_FILE = "catalog.csv"
SCHEMA_FILE = "attribute_schema.json"
DEFAULT_LOG_DIR = "logs/catalog"


def load_config(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)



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
