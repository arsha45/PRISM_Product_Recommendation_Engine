"""``python main.py ingestion [run|schema]``: the dataset → catalog.csv + attribute_schema.json
(docs/specs/ingestion.md §2.2).

    python main.py ingestion [run] [--input data/raw/livostyle/products.json] [--config config/ingestion.json]
                                   [--output-dir data/processed] [--log-dir logs/catalog] [--verbose]
    python main.py ingestion schema --csv data/processed/catalog.csv [--output data/processed/attribute_schema.json]

``run`` exits 0 when every check in docs/specs/ingestion.md §6 passes, 1 otherwise. ``schema`` only
re-generates the attribute schema from a catalogue CSV.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from src.common.files import read_csv
from src.ingestion.attribute_schema import generate_schema, write_schema
from src.ingestion.pipeline import DEFAULT_LOG_DIR, run

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python main.py ingestion", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", nargs="?", choices=["run", "schema"], default="run")
    parser.add_argument("--input", default="data/raw/livostyle/products.json")
    parser.add_argument("--config", default="config/ingestion.json")
    parser.add_argument("--output-dir", default="data/processed")
    parser.add_argument("--log-dir", default=DEFAULT_LOG_DIR)
    parser.add_argument("--csv", help="schema: catalogue CSV, e.g. data/processed/catalog.csv")
    parser.add_argument("--output", default="data/processed/attribute_schema.json", help="schema: output file")
    parser.add_argument("--verbose", action="store_true", help="DEBUG lines on the console too")
    args = parser.parse_args(argv)
    if args.step == "schema":
        if not args.csv:
            parser.error("schema needs --csv")
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        with open(args.config, encoding="utf-8") as f:
            config = json.load(f)
        schema, _ = generate_schema(read_csv(args.csv), config["schema"])
        write_schema(schema, args.output)
        logger.info("Schema written to %s", args.output)
        return 0
    code, _ = run(args.input, args.config, args.output_dir, args.log_dir, args.verbose)
    return code


if __name__ == "__main__":
    sys.exit(main())
