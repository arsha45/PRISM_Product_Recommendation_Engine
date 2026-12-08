"""Runs the pipeline on the pinned snapshot and checks phase_1.md §6."""

import json
from pathlib import Path

import pytest

from src.catalog.pipeline import CATALOG_FILE, SCHEMA_FILE, run
from src.common.csv_io import read_csv, sha256_file

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / "data/raw/livostyle/products.json"
CONFIG = ROOT / "src/catalog/config/config.json"

pytestmark = pytest.mark.skipif(not INPUT.exists(), reason="snapshot not copied to data/raw/livostyle/")


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """Two independent runs on the same input and config."""
    results = []
    for name in ("run1", "run2"):
        base = tmp_path_factory.mktemp(name)
        code, summary = run(INPUT, CONFIG, base / "processed", base / "logs")
        results.append((code, summary, base))
    return results


@pytest.fixture(scope="module")
def first(runs):
    return runs[0]


@pytest.fixture(scope="module")
def catalog(first):
    return read_csv(first[2] / "processed" / CATALOG_FILE)


@pytest.fixture(scope="module")
def config():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def test_exit_code_and_every_check_passes(first):
    code, summary, _ = first
    failed = [c for c in summary["checks"] if not c["passed"]]
    assert failed == []
    assert code == 0
    assert [c["check"] for c in summary["checks"]] == [
        "counts", "row_balance", "unique_keys", "prices",
        "required_fields", "schema", "repeatable", "spot_check",
    ]


def test_counts(first, catalog, config):
    assert first[1]["products_in"] == config["expected"]["products"] == 2938
    assert len(catalog) == config["expected"]["rows"] == 20766


def test_unique_keys(catalog):
    assert catalog["sku"].is_unique
    assert not catalog.duplicated(subset=["product_id", "color", "size"]).any()


def test_prices(catalog):
    assert (catalog["price_inr"].astype(int) > 0).all()
    assert catalog["price_inr"].str.endswith("99").all()


def test_required_fields(catalog, config):
    for column in config["expected"]["required_columns"]:
        assert (catalog[column].str.strip() != "").all(), column


def test_schema_matches_section_5(first, config):
    got = first[1]["schema_columns"]
    want = config["expected"]["schema"]
    assert set(got) == set(want)
    for column, spec in want.items():
        assert got[column]["type"] == spec["type"], column
        if "distinct" in spec:
            assert got[column]["distinct"] == spec["distinct"], column
    schema = json.loads((first[2] / "processed" / SCHEMA_FILE).read_text(encoding="utf-8"))
    assert "7" in schema["size"]["rules"]["values"]  # numeric sizes stay filterable


def test_repeatable_across_runs(runs):
    (_, _, a), (_, _, b) = runs
    for name in (CATALOG_FILE, SCHEMA_FILE):
        assert sha256_file(a / "processed" / name) == sha256_file(b / "processed" / name), name


def test_spot_check(catalog):
    rows = catalog[catalog["handle"] == "openwork-v-neck-slit-cover-up"]
    assert rows["color"].nunique() == 3
    assert set(rows["size"]) == {"One Size"}
    assert set(rows["price_usd"]) == {"28.99"}
    assert set(rows["price_inr"]) == {"2599"}


def test_columns_follow_config(catalog, config):
    assert list(catalog.columns) == [c["name"] for c in config["output_schema"]]


def test_logs_and_run_summary_written(first):
    _, summary, base = first
    logs = base / "logs"
    assert len(list(logs.glob("pipeline_*.log"))) == 1
    summary_files = list(logs.glob("run_summary_*.json"))
    assert len(summary_files) == 1
    saved = json.loads(summary_files[0].read_text(encoding="utf-8"))
    assert saved["source"]["commit"] == "0ce98ce4412b0c7b6b76d8fe809c1e78c7e16b5f"
    assert saved["fx_usd_inr"] == 88
    assert len(saved["input"]["sha256"]) == 64 and len(saved["config"]["sha256"]) == 64
    assert saved["passed"] is True
