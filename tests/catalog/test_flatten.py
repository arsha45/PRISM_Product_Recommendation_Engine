import json
from pathlib import Path

import pytest

from src.catalog.flatten import (
    flatten_products,
    join_pipe,
    join_tags,
    resolve_path,
    usd_to_inr,
    validate_output_schema,
)

CONFIG_PATH = Path(__file__).resolve().parents[2] / "src/catalog/config/config.json"


@pytest.fixture(scope="module")
def config():
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def make_product(**overrides):
    product = {
        "id": "p1",
        "handle": "test-dress",
        "title": "Test Dress",
        "url": "https://example.com/products/test-dress",
        "product_type": "Dress",
        "tags": ["boho", "Ship From Overseas", "casual", "livo-video"],
        "description": "A dress.",
        "category": {"id": "1", "name": "Dresses", "full_path": "Apparel > Dresses"},
        "featured_image_url": "https://cdn/a.webp",
        "images": [{"url": "https://cdn/a.webp"}, {"url": "https://cdn/b.webp"}],
        "variants": [
            {"sku": "s1", "price_usd": 8.99, "options": {"Color": "BLACK", "Size": "onesize"}},
            {"sku": "s2", "price_usd": 49.99, "options": {"Color": "Red", "Size": "M"}},
        ],
        "metafields": {"material": "Cotton", "fit": "Relaxed", "length": "Full-length", "ai_summary": "Sum."},
        "reviews": {"rating": 4.8, "count": 5},
        "created_at": "2025-05-16T14:22:02Z",
        "updated_at": "2026-10-16T17:04:31Z",
    }
    product.update(overrides)
    return product


@pytest.mark.parametrize(
    "usd, inr", [(8.99, "799"), (28.99, "2599"), (49.99, "4399"), (498.99, "43999"), (43.99, "3899")]
)
def test_usd_to_inr_examples(usd, inr):
    assert usd_to_inr(usd, {"fx_usd_inr": 88}) == inr


def test_usd_to_inr_exact_hundred_is_not_bumped():
    # 25.00 × 88 = 2200.00 exactly: ceil keeps 22 hundreds → 2199 (no float error to 2299).
    assert usd_to_inr(25.0, {"fx_usd_inr": 88}) == "2199"


def test_usd_to_inr_missing_price_is_empty():
    assert usd_to_inr(None, {"fx_usd_inr": 88}) == ""


def test_join_tags_drops_configured_tags_and_keeps_order():
    cfg = {"drop_tags": ["Ship From Overseas", "livo-video"]}
    assert join_tags(["boho", "Ship From Overseas", "casual", "livo-video"], cfg) == "boho; casual"


def test_join_pipe():
    assert join_pipe(["a", "b", "c"], {}) == "a|b|c"
    assert join_pipe(None, {}) == ""


def test_resolve_path_product_variant_and_list():
    product = make_product()
    variant = product["variants"][0]
    assert resolve_path("category.name", product, variant) == "Dresses"
    assert resolve_path("variant.options.Size", product, variant) == "onesize"
    assert resolve_path("images[].url", product, variant) == ["https://cdn/a.webp", "https://cdn/b.webp"]
    assert resolve_path("metafields.season", product, variant) is None


def test_one_row_per_variant_with_product_fields_repeated(config):
    df = flatten_products([make_product()], config)
    assert len(df) == 2
    assert list(df["sku"]) == ["s1", "s2"]
    assert set(df["product_id"]) == {"p1"}
    assert set(df["title"]) == {"Test Dress"}
    assert list(df["price_inr"]) == ["799", "4399"]


def test_columns_follow_config_order(config):
    df = flatten_products([make_product()], config)
    assert list(df.columns) == [c["name"] for c in config["output_schema"]]


def test_values_keep_original_spelling_and_missing_stay_empty(config):
    row = flatten_products([make_product()], config).iloc[0]
    assert row["color"] == "BLACK"
    assert row["size"] == "onesize"
    assert row["length"] == "Full-length"
    assert row["season"] == ""
    assert row["closure"] == ""


def test_transforms_and_number_text(config):
    row = flatten_products([make_product()], config).iloc[0]
    assert row["tags"] == "boho; casual"
    assert row["image_urls"] == "https://cdn/a.webp|https://cdn/b.webp"
    assert row["price_usd"] == "8.99"
    assert row["rating"] == "4.8"
    assert row["review_count"] == "5"


def test_missing_reviews_stay_empty_not_nan(config):
    product = make_product(reviews={"rating": None, "count": None})
    row = flatten_products([product], config).iloc[0]
    assert row["rating"] == "" and row["review_count"] == ""


def test_product_without_variants_gives_no_rows(config):
    assert len(flatten_products([make_product(variants=[])], config)) == 0


def test_invalid_output_schema_is_rejected():
    with pytest.raises(ValueError):
        validate_output_schema([{"name": "x", "path": "a", "transform": "nope"}])
    with pytest.raises(ValueError):
        validate_output_schema([{"name": "x"}])
    with pytest.raises(ValueError):
        validate_output_schema([{"name": "x", "path": "a"}, {"name": "x", "path": "b"}])
