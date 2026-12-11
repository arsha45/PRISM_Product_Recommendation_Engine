"""Hard filters: validated against attribute_schema.json, then turned into SQL conditions (architecture §8.4).
PURE."""

from __future__ import annotations

RANGE_OPS = {"$eq": "=", "$lt": "<", "$gt": ">", "$gte": ">=", "$lte": "<="}


RANGE_COLUMNS = ("price_inr", "rating", "review_count")       # number_range columns stored in the table


def clean_filters(raw: dict | None, schema: dict, filter_columns: list[str]) -> tuple[dict, list[str]]:
    """Validate filters against attribute_schema.json (architecture §8.4).

    Enum columns (``filter_columns`` and ``size``) take a value or a list of values (any of them
    matches, D-19); unknown values are dropped with a warning. ``price_inr``, ``rating`` and
    ``review_count`` take ``{"$gte": 1000, "$lte": 3000}``-style ranges. ``sizes`` is read as ``size``.
    Returns (clean filters, warnings)."""
    enums = {c: set(v["rules"]["values"]) for c, v in schema.items()
             if v.get("type") == "enum" and (c in filter_columns or c == "size")}
    ranges = {c: set(v["rules"].get("operators", RANGE_OPS)) for c, v in schema.items()
              if v.get("type") == "number_range" and c in RANGE_COLUMNS}
    out: dict = {}
    warnings: list[str] = []
    for key, value in (raw or {}).items():
        col = "size" if key == "sizes" else key
        if col in ranges:
            if not isinstance(value, dict):
                warnings.append(f"{key}: expected a range like {{\"$lte\": 3000}}, got {value!r}; dropped")
                continue
            ops = {}
            for op, num in value.items():
                if op not in RANGE_OPS or op not in ranges[col]:
                    warnings.append(f"{key}: unknown operator {op!r}; dropped")
                elif isinstance(num, bool) or not isinstance(num, (int, float)):
                    warnings.append(f"{key} {op}: not a number ({num!r}); dropped")
                else:
                    ops[op] = float(num)
            if ops:
                out[col] = ops
        elif col in enums:
            items = value if isinstance(value, list) else [value]
            keep = []
            for item in items:
                v = str(item).strip().lower()
                if v in enums[col]:
                    keep.append(v)
                else:
                    warnings.append(f"{key}: {item!r} is not a value in attribute_schema.json; dropped")
            if keep:
                out[col] = sorted(set(keep), key=keep.index)
        else:
            warnings.append(f"unknown filter {key!r}; dropped")
    return out, warnings


def filter_sql(filters: dict, include_out_of_stock: bool) -> tuple[list[str], dict]:
    """Clean filters → WHERE conditions and their parameters. Column names come only from the
    validated keys; every value is a parameter."""
    conds: list[str] = []
    params: dict = {}
    if not include_out_of_stock:
        conds.append("in_stock")
    for i, (col, value) in enumerate(sorted(filters.items())):
        if col in RANGE_COLUMNS:
            for j, (op, num) in enumerate(sorted(value.items())):
                conds.append(f"{col} {RANGE_OPS[op]} %(f{i}_{j})s")
                params[f"f{i}_{j}"] = num
        elif col == "size":
            conds.append(f"{'sizes' if include_out_of_stock else 'sizes_in_stock'} && %(f{i})s::text[]")
            params[f"f{i}"] = list(value)
        else:
            conds.append(f"(attrs ->> %(c{i})s) = ANY(%(f{i})s::text[])")
            params[f"c{i}"], params[f"f{i}"] = col, list(value)
    return conds, params
