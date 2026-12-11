"""PRISM product search: one entry point for every stage.

    python main.py ingestion [run|schema] [flags]     dataset → catalog.csv + attribute_schema.json
    python main.py shop-load <step> [--apply] [flags]  catalog → Saleor + Odoo (ran on .76; writes only with --apply)
    python main.py search <step> [flags]               the search index: build, swap, stock, shop-sync, query, verify…

Add --help after a stage for its steps, e.g. ``python main.py search --help``.
"""

from __future__ import annotations

import importlib
import sys

STAGES = {"ingestion": "src.cli.ingestion", "shop-load": "src.cli.shop_load", "search": "src.cli.search"}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in STAGES:
        print(__doc__.strip())
        return 0 if argv in ([], ["-h"], ["--help"]) else 2
    return importlib.import_module(STAGES[argv[0]]).main(argv[1:])


if __name__ == "__main__":
    sys.exit(main())
