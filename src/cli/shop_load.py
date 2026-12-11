"""``python main.py shop-load <step>``: the catalogue → Saleor + Odoo load (docs/specs/shop_load.md §2.2).

    python main.py shop-load server-checks
    python main.py shop-load plan
    python main.py shop-load saleor-setup     [--apply]
    python main.py shop-load saleor-products  [--apply] [--pilot | --handles a,b | --limit N]
    python main.py shop-load saleor-media     [--apply] [--pilot | --handles … | --limit N] [--workers 4]
    python main.py shop-load odoo-prepare     [--apply] [--d17-confirmed]
    python main.py shop-load odoo-products    [--apply] [--d17-confirmed] [--pilot | --handles … | --limit N]
    python main.py shop-load odoo-stock       [--apply] [--pilot | --handles … | --limit N]
    python main.py shop-load verify           [--pilot | --handles … | --limit N]

Without --apply nothing is written. Exit 0 on success, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

from src.common.files import sha256_file
from src.common.logging_setup import run_timestamp, setup_logging
from src.common.report import ShopLoadReport
from src.common.settings import load_env, require
from src.shop_load.plan.build_plan import build_plan, load_alts, load_catalog
from src.shop_load.plan.model import Plan

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = "config/shop_load.json"
STEPS = ["server-checks", "plan", "saleor-setup", "saleor-products", "saleor-media",
         "odoo-prepare", "odoo-products", "odoo-stock", "verify"]


class Context:
    """Everything a step needs: config, plan (selected), lazy clients, report."""

    def __init__(self, args: argparse.Namespace, config: dict, full_plan: Plan, plan: Plan, report: ShopLoadReport):
        self.args, self.config, self.full_plan, self.plan, self.report = args, config, full_plan, plan, report
        self.apply: bool = getattr(args, "apply", False)
        self._saleor = self._odoo = None

    @property
    def saleor(self):
        if self._saleor is None:
            from src.clients.saleor_admin import SaleorClient
            self._saleor = SaleorClient(require("SALEOR_GRAPHQL_URL"), require("SALEOR_APP_TOKEN"))
        return self._saleor

    @property
    def odoo(self):
        if self._odoo is None:
            from src.clients.odoo_rpc import OdooClient
            self._odoo = OdooClient(require("ODOO_URL"), require("ODOO_DB"), require("ODOO_USER"),
                                    require("ODOO_API_KEY"))
        return self._odoo


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python main.py shop-load", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=STEPS)
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--apply", action="store_true", help="write to the live systems (default: dry run)")
    sel = ap.add_mutually_exclusive_group()
    sel.add_argument("--pilot", action="store_true", help="only the pilot products in the config")
    sel.add_argument("--handles", help="comma-separated product handles")
    ap.add_argument("--limit", type=int, help="first N products (after --pilot/--handles)")
    ap.add_argument("--workers", type=int, help="saleor-media: parallel products")
    ap.add_argument("--d17-confirmed", action="store_true",
                    help="odoo-prepare/odoo-products: the D-17 patch is deployed and Odoo was restarted")
    ap.add_argument("--rebaseline", action="store_true", help="plan: overwrite the channel baseline")
    ap.add_argument("--verbose", action="store_true")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    ts = run_timestamp()
    setup_logging("logs/loader", prefix="loader", verbose=args.verbose, timestamp=ts)
    load_env()
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))

    catalog_sha = sha256_file(config["catalog"])
    if catalog_sha != config["catalog_sha256"]:
        logger.error("catalog.csv SHA-256 %s != %s (docs/specs/shop_load.md §2.3); re-run Phase 1", catalog_sha, config["catalog_sha256"])
        return 1
    full = build_plan(load_catalog(config["catalog"]), config, load_alts(config["products_json"]))
    handles = config["pilot_handles"] if args.pilot else (args.handles.split(",") if args.handles else None)
    plan = full.select(handles, args.limit) if (handles or args.limit) else full
    scope = ("pilot" if args.pilot else f"handles {args.handles}" if args.handles else "all products") + \
            (f", limit {args.limit}" if args.limit else "") + f" ({len(plan.products)} products, {len(plan.variants)} SKUs)"
    apply = getattr(args, "apply", False)
    report = ShopLoadReport(args.step, apply=apply, scope=scope, source_commit=config["source_commit"],
                    catalog_sha256=catalog_sha, timestamp=ts)
    ctx = Context(args, config, full, plan, report)
    for p in full.problems:
        report.problem(f"plan: {p}")

    logger.info("Phase 2 %s (%s) — %s", args.step, "APPLY" if apply else "dry run", scope)
    started = time.monotonic()
    try:
        step_fn(args.step)(ctx)
    except SystemExit as exc:
        if exc.code not in (0, None):
            report.problem(str(exc.code))
    except Exception as exc:  # report every failure, then exit 1
        logger.exception("step failed")
        report.problem(f"{type(exc).__name__}: {exc}")
    report.count("time (s)", round(time.monotonic() - started))
    report.write("reports")
    logger.info("%s: %s in %.0fs", args.step, "OK" if report.ok else "PROBLEMS", time.monotonic() - started)
    return 0 if report.ok else 1


def step_fn(step: str):
    if step == "server-checks":
        from src.shop_load.server_checks import run_server_checks
        return lambda ctx: run_server_checks(ctx.plan, ctx.config, ctx.saleor, ctx.odoo, ctx.report)
    if step == "plan":
        from src.shop_load.preview import run_plan
        return run_plan
    if step == "saleor-setup":
        from src.shop_load.saleor.setup import run as fn
    elif step == "saleor-products":
        from src.shop_load.saleor.products import run as fn
    elif step == "saleor-media":
        from src.shop_load.saleor.media import run as fn
    elif step == "odoo-prepare":
        from src.shop_load.odoo.products import run_prepare as fn
    elif step == "odoo-products":
        from src.shop_load.odoo.products import run as fn
    elif step == "odoo-stock":
        from src.shop_load.odoo.stock import run as fn
    else:
        from src.shop_load.verify import run as fn
    return fn


if __name__ == "__main__":
    sys.exit(main())
