"""WP4 search index CLI (wp4_index.md §3.2).

    python3 -m src.search_index.run checks          # read-only server checks (§10)
    python3 -m src.search_index.run init-db         # schema and base tables in PRISM_Product_Search (§4.2)
    python3 -m src.search_index.run load-id-map     # data/processed/id_map.csv → search.id_map [--dry-run]
    python3 -m src.search_index.run resolve-queries # test-query rules → correct products (§7.1), no DB
    python3 -m src.search_index.run model-test [--models a,b] [--variants with,without]   # §7
    python3 -m src.search_index.run build [--dry-run]   # new index version + §9 checks; never made live (§6.1)
    python3 -m src.search_index.run swap --version N [--yes] [--dry-run]   # make version N live (§6.1)
    python3 -m src.search_index.run stock [--dry-run]       # Odoo free stock → live index (§6.2)
    python3 -m src.search_index.run shop-sync [--dry-run]   # Saleor women channel → live index (§6.3)
    python3 -m src.search_index.run verify                  # every §9 check on the live index, read-only
    python3 -m src.search_index.run watch                   # stock + shop-sync on the schedule; Ctrl-C stops
    python3 -m src.search_index.run query "red midi dress" ["black kurti" …] [--filters JSON]
            [--mode hybrid|dense|lexical] [--limit 10] [--include-out-of-stock]   # no text: a prompt (§8)

Nothing is ever written to Saleor or Odoo. Exit 0 on success, 1 otherwise.
Each step writes reports/wp4_<step>_<timestamp>.md.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from src.common.logger_config import run_timestamp, setup_logging
from src.loader.env import load_env, require
from src.search_index.report import Report

logger = logging.getLogger("src.search_index.run")

DEFAULT_CONFIG = "src/search_index/config/config.json"
STEPS = ["checks", "init-db", "load-id-map", "resolve-queries", "model-test", "build", "swap", "stock",
         "shop-sync", "verify", "watch", "query"]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python3 -m src.search_index.run", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=STEPS)
    ap.add_argument("text", nargs="*", help="query: one or more searches (none: an interactive prompt)")
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--dry-run", action="store_true", help="read and report, write nothing")
    ap.add_argument("--models", help="model-test: comma-separated config model names (default: all)")
    ap.add_argument("--variants", help="model-test: with,without (default: both)")
    ap.add_argument("--part", action="store_true", help=argparse.SUPPRESS)   # child process for one model
    ap.add_argument("--merge-only", action="store_true", help="model-test: only merge existing part files")
    ap.add_argument("--version", type=int, help="swap: the index version to make live")
    ap.add_argument("--yes", action="store_true", help="swap: confirm without asking")
    ap.add_argument("--filters", help='query: JSON, e.g. \'{"price_inr": {"$lte": 3000}, "size": ["m"]}\'')
    ap.add_argument("--mode", choices=["hybrid", "dense", "lexical"], default="hybrid", help="query: lists to use")
    ap.add_argument("--limit", type=int, default=10, help="query: cards to show")
    ap.add_argument("--include-out-of-stock", action="store_true", help="query: show out-of-stock entries too")
    ap.add_argument("--verbose", action="store_true")
    return ap.parse_args(argv)


def run_step(step: str, config: dict, report: Report, dry_run: bool, args=None) -> None:
    if step == "checks":
        from src.search_index.checks import run
        run(config, report)
        return
    if step == "watch":
        from src.search_index.watch import run
        run(config, report)
        return
    if step == "resolve-queries":
        from src.search_index.eval_set import run_resolve
        run_resolve(config, report, dry_run=dry_run)
        return
    from src.search_index import db
    with db.connect(require("PRISM_SEARCH_DSN")) as conn:
        if step == "init-db":
            if dry_run:
                report.count("tables present", ", ".join(db.existing_tables(conn)) or "none")
                return
            tables = db.init_db(conn)
            missing = [t for t in db.BASE_TABLES if t not in tables]
            report.check("base tables", not missing,
                         f"search.{', search.'.join(tables)}" + (f"; missing {missing}" if missing else ""))
        elif step == "load-id-map":
            from src.search_index.id_map_load import run
            run(config, conn, report, dry_run=dry_run)
        elif step == "swap":
            from src.search_index.swap import run
            run(config, conn, report, version=args.version, yes=args.yes, dry_run=dry_run)
        elif step == "stock":
            from src.search_index.stock import run
            run(config, conn, report, dry_run=dry_run)
        elif step == "shop-sync":
            from src.search_index.shop_sync import run
            run(config, conn, report, dry_run=dry_run)
        elif step == "verify":
            from src.search_index.verify import run
            run(config, conn, report)
        elif step == "query":
            from src.search_index.query import run
            run(config, conn, report, texts=args.text, filters_json=args.filters, mode=args.mode, limit=args.limit,
                include_out_of_stock=args.include_out_of_stock)
        elif step == "build":
            from src.search_index.build import run
            run(config, conn, report, dry_run=dry_run)
        elif step == "model-test":
            from src.search_index.model_test import run
            run(config, conn, report, models=args.models.split(",") if args and args.models else None,
                variants=args.variants.split(",") if args and args.variants else None, timestamp=report.timestamp,
                part=bool(args and args.part), merge_only=bool(args and args.merge_only))


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    ts = run_timestamp()
    setup_logging("logs/search_index", prefix="search_index", verbose=args.verbose, timestamp=ts)
    load_env()
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    report = Report(args.step, dry_run=args.dry_run, timestamp=ts)
    report.set("Host", os.uname().nodename)
    logger.info("WP4 %s%s", args.step, " (dry run)" if args.dry_run else "")
    started = time.monotonic()
    try:
        run_step(args.step, config, report, args.dry_run, args)
    except SystemExit as exc:
        if exc.code not in (0, None):
            report.problem(str(exc.code))
    except Exception as exc:  # report every failure, then exit 1
        logger.exception("step failed")
        report.problem(f"{type(exc).__name__}: {exc}")
    report.write("reports")
    logger.info("%s: %s in %.1fs", args.step, "OK" if report.ok else "PROBLEMS", time.monotonic() - started)
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
