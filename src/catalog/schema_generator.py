"""Generate the filter schema from the flat catalogue (phase_1.md §5).

Logic from ``poc1_virtual_shopping_bot/scripts/pipeline/csv_schema_generator.py``,
with the settings read from ``config.json["schema"]`` instead of ``.env``:

- ``document_columns`` and ``skip_columns`` are left out;
- column names and values are stripped; empty values are ignored;
- only numbers                          → ``number_range``;
- only dates                            → ``date``;
- ≤ ``enum_max_unique_values`` distinct
  lower-cased values                    → ``enum`` with the sorted value list;
- otherwise                             → ``string`` (free text).

Two deliberate changes from the old script:
1. In an enum, numeric-looking values are kept in the value list. The old script
   dropped them, so ring and shoe sizes such as ``7`` or ``8.5`` could not be filtered.
2. Columns are emitted in CSV order, so the JSON is byte-for-byte repeatable
   (the old script walked a ``set``).
"""

from __future__ import annotations

import argparse
import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from src.common.csv_io import read_csv, write_bytes

logger = logging.getLogger(__name__)

RANGE_OPERATORS = ["$eq", "$lt", "$gt", "$gte", "$lte"]
DEFAULT_ENUM_MAX_UNIQUE_VALUES = 50

DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)


def is_number(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False


def is_date(value: str) -> bool:
    for fmt in DATE_FORMATS:
        try:
            datetime.strptime(value, fmt)
            return True
        except ValueError:
            continue
    return False


@dataclass
class ColumnProfile:
    numeric: int = 0
    date: int = 0
    string: int = 0
    values: set[str] = field(default_factory=set)  # lower-cased, every non-empty value

    @property
    def distinct(self) -> int:
        return len(self.values)


def _normalise(names) -> set[str]:
    return {str(n).strip().lower() for n in names or [] if str(n).strip()}


def profile_columns(df: pd.DataFrame, schema_config: dict) -> dict[str, ColumnProfile]:
    """Count numeric / date / text values per schema column, in CSV order."""
    excluded = _normalise(schema_config.get("document_columns")) | _normalise(
        schema_config.get("skip_columns")
    )
    profiles: dict[str, ColumnProfile] = {}
    for column in df.columns:
        name = str(column).strip().lower()
        if not name or name in excluded:
            continue
        profile = profiles.setdefault(name, ColumnProfile())
        for raw in df[column]:
            value = "" if raw is None else str(raw).strip()
            if not value:
                continue
            if is_number(value):
                profile.numeric += 1
            elif is_date(value):
                profile.date += 1
            else:
                profile.string += 1
            profile.values.add(value.lower())
    # A column with no values at all gets no type (as in the old script).
    return {name: p for name, p in profiles.items() if p.numeric or p.date or p.string}


def build_schema(profiles: dict[str, ColumnProfile], enum_max_unique_values: int) -> dict:
    schema = {}
    for name, p in profiles.items():
        if p.numeric > 0 and p.string == 0 and p.date == 0:
            schema[name] = {"type": "number_range", "rules": {"operators": list(RANGE_OPERATORS)}}
        elif p.date > 0 and p.numeric == 0 and p.string == 0:
            schema[name] = {"type": "date", "rules": {"operators": list(RANGE_OPERATORS)}}
        elif 0 < p.distinct <= enum_max_unique_values:
            schema[name] = {"type": "enum", "rules": {"values": sorted(p.values)}}
        else:
            schema[name] = {"type": "string", "rules": {"description": "free text attribute"}}
    return schema


def generate_schema(df: pd.DataFrame, schema_config: dict) -> tuple[dict, dict[str, ColumnProfile]]:
    """Return ``(schema, profiles)`` for a catalogue frame."""
    limit = int(schema_config.get("enum_max_unique_values", DEFAULT_ENUM_MAX_UNIQUE_VALUES))
    profiles = profile_columns(df, schema_config)
    schema = build_schema(profiles, limit)
    logger.info("Schema: %d filter attributes (enum limit %d)", len(schema), limit)
    return schema, profiles


def schema_to_bytes(schema: dict) -> bytes:
    return (json.dumps(schema, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def write_schema(schema: dict, path: str | Path) -> str:
    """Write the schema JSON and return its SHA-256."""
    return write_bytes(schema_to_bytes(schema), path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate attribute_schema.json from a catalogue CSV.")
    parser.add_argument("csv", help="catalogue CSV, e.g. data/processed/catalog.csv")
    parser.add_argument("--config", default="src/catalog/config/config.json")
    parser.add_argument("--output", default="data/processed/attribute_schema.json")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with open(args.config, encoding="utf-8") as f:
        config = json.load(f)
    schema, _ = generate_schema(read_csv(args.csv), config["schema"])
    write_schema(schema, args.output)
    logger.info("Schema written to %s", args.output)


if __name__ == "__main__":
    main()
