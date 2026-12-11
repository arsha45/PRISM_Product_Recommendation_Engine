"""Server checks, read-only, run first (docs/specs/search_index.md §10).

Writes nothing anywhere except the report. Each check is independent: a failure is reported
and the next check still runs.
"""

from __future__ import annotations

import csv
import logging
import os
import shutil
from pathlib import Path

import requests

from src.clients import odoo_readonly
from src.common.files import sha256_file
from src.common.report import SearchReport

logger = logging.getLogger(__name__)

GB = 1024 ** 3


def _meminfo() -> dict[str, int]:
    out = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            out[key] = int(value.split()[0]) * 1024
    except OSError:
        pass
    return out


def hf_cache_dir() -> Path:
    if os.environ.get("HF_HOME"):
        return Path(os.environ["HF_HOME"]).expanduser()
    return Path.home() / ".cache" / "huggingface"


def check_machine(report: SearchReport) -> None:
    mem = _meminfo()
    disk = shutil.disk_usage(Path.cwd())
    cache = hf_cache_dir()
    probe = cache if cache.exists() else next(p for p in cache.parents if p.exists())
    cache_free = shutil.disk_usage(probe).free
    report.check("1 machine", True,
                 f"{os.cpu_count()} CPUs; RAM {mem.get('MemTotal', 0) / GB:.1f} GB total, "
                 f"{mem.get('MemAvailable', 0) / GB:.1f} GB available; repo disk free {disk.free / GB:.0f} GB; "
                 f"HF cache {cache} ({'exists' if cache.exists() else 'not created yet'}), "
                 f"{cache_free / GB:.0f} GB free")


def check_search_db(report: SearchReport, dsn: str | None) -> None:
    if not dsn:
        report.check("2 PRISM_Product_Search", False, "PRISM_SEARCH_DSN not set in .env")
        return
    from src.vectordb import connection
    try:
        with connection.connect(dsn) as conn, conn.cursor() as cur:
            cur.execute("SELECT current_database(), current_user, current_setting('server_version')")
            dbname, user, version = cur.fetchone()
            cur.execute("SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector', 'pg_trgm')")
            ext = dict(cur.fetchall())
            cur.execute("SELECT has_database_privilege(current_user, current_database(), 'CREATE')")
            can_create = cur.fetchone()[0]
    except Exception as exc:
        report.check("2 PRISM_Product_Search", False, f"cannot connect: {type(exc).__name__}: {exc}")
        return
    vector = ext.get("vector", "")
    vector_ok = bool(vector) and tuple(int(x) for x in vector.split(".")[:2]) >= (0, 8)
    ok = vector_ok and "pg_trgm" in ext and can_create and version.split(".")[0] == "18"
    report.check("2 PRISM_Product_Search", ok,
                 f"database {dbname}, login {user}, PostgreSQL {version}; vector {vector or 'MISSING'} "
                 f"(need ≥ 0.8), pg_trgm {ext.get('pg_trgm', 'MISSING')}; can create objects: {can_create}")


def check_odoo(report: SearchReport, dsn: str | None, config: dict) -> None:
    if not dsn:
        report.check("3 Odoo (read-only)", False, "ODOO_RO_DSN not set in .env")
        return
    o = config["odoo"]
    exp = config["expected"]
    try:
        conn = odoo_readonly.connect(dsn)
    except Exception as exc:
        report.check("3 Odoo (read-only)", False,
                     f"cannot connect from this host: {type(exc).__name__}. If .76's PostgreSQL refuses "
                     "the host, stop and ask: allowing it is a change on .76 (Appendix A)")
        return
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW transaction_read_only")
            read_only = cur.fetchone()[0]
            cur.execute("SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user")
            user, superuser = cur.fetchone()
            cur.execute("SELECT has_table_privilege(current_user, 'stock_quant', 'INSERT') "
                        "OR has_table_privilege(current_user, 'stock_quant', 'UPDATE')")
            can_write = cur.fetchone()[0]
            path = odoo_readonly.women_path(cur, o["women_categ_id"])
            cur.execute("""SELECT count(DISTINCT t.id), count(p.id)
                           FROM product_template t
                           JOIN product_category c ON c.id = t.categ_id
                           JOIN product_product p ON p.product_tmpl_id = t.id
                           WHERE c.parent_path LIKE %s AND t.active AND p.active
                             AND COALESCE(p.default_code, '') <> ''""", (path,))
            templates, skus = cur.fetchone()
            cur.execute("SELECT count(*) FROM stock_warehouse WHERE code = %s", (o["warehouse_code"],))
            warehouses = cur.fetchone()[0]
        conn.rollback()
    except Exception as exc:
        report.check("3 Odoo (read-only)", False, f"query failed: {type(exc).__name__}: {exc}")
        return
    finally:
        conn.close()
    report.check("3a Odoo session read-only", read_only == "on", f"transaction_read_only = {read_only}")
    report.check("3b Odoo login not superuser", not superuser, f"login {user}, superuser {superuser}")
    if can_write:
        report.warn(f"Odoo login {user} has INSERT/UPDATE rights on stock_quant; every session is forced "
                    "read-only (D-10, R-16). Use a dedicated read-only login before the move to .173.")
    counts_ok = templates >= exp["products"] and skus >= exp["skus"]
    report.check("3c Odoo women catalogue", counts_ok,
                 f"category {o['women_categ_id']}: {templates} active templates (catalogue {exp['products']}), "
                 f"{skus} active SKUs (catalogue {exp['skus']})")
    if counts_ok and (templates > exp["products"] or skus > exp["skus"]):
        report.warn(f"Odoo has more women products than the catalogue ({templates - exp['products']} templates, "
                    f"{skus - exp['skus']} SKUs): products added after the load (D-6, picked up by shop-sync)")
    report.check("3d Odoo warehouse", warehouses == 1, f"{o['warehouse_code']}: {warehouses} found")


def check_saleor(report: SearchReport, url: str | None, config: dict) -> None:
    if not url:
        report.check("4 Saleor public API", False, "SALEOR_GRAPHQL_URL not set in .env")
        return
    from src.clients.saleor_public import SaleorPublic
    channel, expected = config["saleor"]["channel"], config["expected"]["products"]
    try:
        total = SaleorPublic(url, retries=2).product_count(channel)
    except Exception as exc:
        report.check("4 Saleor public API", False, f"{type(exc).__name__}: {exc}")
        return
    report.check("4 Saleor public API", total >= expected,
                 f"products(channel: \"{channel}\") without a token: {total} (catalogue {expected})")
    if total > expected:
        report.warn(f"Saleor women channel has {total - expected} products beyond the catalogue (D-6)")


def check_inputs(report: SearchReport, config: dict) -> None:
    exp = config["expected"]
    for name, key, sha_key in (("5a catalog.csv", "catalog", "catalog_sha256"),
                               ("5b attribute_schema.json", "attribute_schema", "schema_sha256")):
        path = Path(config[key])
        if not path.exists():
            report.check(name, False, f"{path} missing: re-run Phase 1")
            continue
        sha = sha256_file(path)
        report.set(f"{path.name} SHA-256", f"`{sha}`")
        report.check(name, sha == exp[sha_key], f"SHA-256 {sha[:16]}… (expected {exp[sha_key][:16]}…)")
    path = Path(config["id_map"])
    if not path.exists():
        report.check("5c id_map.csv", False, f"{path} missing: copy it from .76 (Appendix A)")
        return
    with open(path, encoding="utf-8", newline="") as f:
        skus = [row["sku"] for row in csv.DictReader(f)]
    sha = sha256_file(path)
    report.set("id_map.csv SHA-256", f"`{sha}`")
    report.check("5c id_map.csv", len(skus) == exp["skus"] and len(set(skus)) == len(skus),
                 f"{len(skus)} rows, {len(set(skus))} distinct SKUs (expected {exp['skus']})")


def check_models(report: SearchReport, config: dict) -> None:
    for name, m in config["models"].items():
        try:
            resp = requests.get(f"https://huggingface.co/api/models/{m['hf_id']}", timeout=20)
            ok = resp.status_code == 200
            info = resp.json() if ok else {}
            detail = (f"{m['hf_id']}: gated={info.get('gated', False)}, "
                      f"licence={next((t.split(':', 1)[1] for t in info.get('tags', []) if t.startswith('license:')), '?')}"
                      if ok else f"{m['hf_id']}: HTTP {resp.status_code}")
            ok = ok and not info.get("gated")
        except requests.RequestException as exc:
            ok, detail = False, f"{m['hf_id']}: {type(exc).__name__}"
        report.check(f"6 model {name}", ok, detail)


def run(config: dict, report: SearchReport) -> None:
    check_machine(report)
    check_search_db(report, os.environ.get("PRISM_SEARCH_DSN"))
    check_odoo(report, os.environ.get("ODOO_RO_DSN"), config)
    check_saleor(report, os.environ.get("SALEOR_GRAPHQL_URL"), config)
    check_inputs(report, config)
    check_models(report, config)
