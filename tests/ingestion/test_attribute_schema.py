import pandas as pd

from src.ingestion.attribute_schema import generate_schema, is_date, is_number, schema_to_bytes

SETTINGS = {
    "enum_max_unique_values": 3,
    "document_columns": ["title"],
    "skip_columns": ["sku"],
}


def frame(**columns):
    return pd.DataFrame(columns, dtype=str)


def test_value_parsers():
    assert is_number("4.5") and is_number("12") and not is_number("m")
    assert is_date("2025-05-16") and is_date("2025-05-16T14:22:02") and not is_date("summer")


def test_number_range():
    schema, _ = generate_schema(frame(price=["799", "2599", ""]), SETTINGS)
    assert schema["price"]["type"] == "number_range"
    assert schema["price"]["rules"]["operators"] == ["$eq", "$lt", "$gt", "$gte", "$lte"]


def test_date():
    schema, _ = generate_schema(frame(launched=["2025-01-01", "2025/02/03"]), SETTINGS)
    assert schema["launched"]["type"] == "date"


def test_enum_values_are_lower_cased_sorted_and_deduplicated():
    schema, profiles = generate_schema(frame(color=["BLACK", "black", "Red", " red ", ""]), SETTINGS)
    assert schema["color"] == {"type": "enum", "rules": {"values": ["black", "red"]}}
    assert profiles["color"].distinct == 2


def test_enum_keeps_numeric_values_in_mixed_column():
    schema, profiles = generate_schema(frame(size=["M", "7", "8.5"]), SETTINGS)
    assert schema["size"]["type"] == "enum"
    assert schema["size"]["rules"]["values"] == ["7", "8.5", "m"]
    assert profiles["size"].distinct == 3


def test_string_above_threshold():
    schema, profiles = generate_schema(frame(best_for=["a", "b", "c", "d"]), SETTINGS)
    assert schema["best_for"] == {"type": "string", "rules": {"description": "free text attribute"}}
    assert profiles["best_for"].distinct == 4


def test_threshold_is_inclusive():
    schema, _ = generate_schema(frame(fit=["a", "b", "c"]), SETTINGS)
    assert schema["fit"]["type"] == "enum"


def test_document_and_skip_columns_are_left_out():
    schema, _ = generate_schema(frame(title=["T"], sku=["s1"], fit=["Slim"]), SETTINGS)
    assert set(schema) == {"fit"}


def test_all_empty_column_gets_no_type():
    schema, _ = generate_schema(frame(season=["", ""], fit=["Slim", "Slim"]), SETTINGS)
    assert "season" not in schema


def test_columns_follow_csv_order_and_output_is_repeatable():
    df = frame(zeta=["x"], alpha=["1"], mid=["y"])
    first, _ = generate_schema(df, SETTINGS)
    second, _ = generate_schema(df, SETTINGS)
    assert list(first) == ["zeta", "alpha", "mid"]
    assert schema_to_bytes(first) == schema_to_bytes(second)


def test_default_threshold_is_old_default_50():
    fifty = [f"{i}x" for i in range(50)]
    assert generate_schema(frame(c=fifty), {})[0]["c"]["type"] == "enum"
    assert generate_schema(frame(c=fifty + ["extra"]), {})[0]["c"]["type"] == "string"
