"""``swap --version N``: make an index version live (docs/specs/search_index.md §6.1 step 7).

1. Check the version: recorded, status ``built``, its table present with the expected entries, and
   built with the model in ``config.json`` (queries are embedded with that model).
2. Show the summary and ask (``--yes`` skips the question; without a terminal it is required).
3. Refresh stock for the version's table (§6.2).
4. In one transaction: point the view ``search.colourway_doc_live`` at the version table and mark it
   live in ``search.index_version``.
5. Read back through the view.

The previous version's table is kept, so ``swap --version <old>`` is the rollback. Writes only to the
local ``PRISM_Product_Search`` database.
"""

from __future__ import annotations

import logging
import sys

from src.sync import stock

logger = logging.getLogger(__name__)

VIEW = "search.colourway_doc_live"


def target_problem(row: dict | None, table_exists: bool, docs_in_table: int | None, config: dict) -> str | None:
    """PURE. Why the version cannot go live, or None."""
    if row is None:
        return "no such version in search.index_version"
    if row["status"] != "built":
        return f"status is '{row['status']}', not 'built' (only a version that passed every check can go live)"
    if not table_exists:
        return f"table search.colourway_doc_v{row['version']} is missing"
    if row["model"] != config["model"]:
        return f"built with {row['model']}, but config.json `model` is {config['model']}"
    if not docs_in_table or docs_in_table != row["docs"]:
        return f"{docs_in_table} entries in the table, but the build recorded {row['docs']}"
    return None


def run(config: dict, conn, report, *, version: int | None, yes: bool = False, dry_run: bool = False) -> None:
    if version is None:
        raise SystemExit("swap needs --version N")
    table = f"colourway_doc_v{int(version)}"
    with conn.cursor() as cur:
        cur.execute("SELECT version, model, dim, docs, re_embedded, status, live, finished_at "
                    "FROM search.index_version WHERE version = %s", (version,))
        r = cur.fetchone()
        row = dict(zip(["version", "model", "dim", "docs", "re_embedded", "status", "live", "finished_at"], r)) \
            if r else None
        cur.execute("SELECT to_regclass(%s) IS NOT NULL", (f"search.{table}",))
        exists = cur.fetchone()[0]
        n = None
        if exists:
            cur.execute(f"SELECT count(*) FROM search.{table}")
            n = cur.fetchone()[0]
        cur.execute("SELECT version FROM search.index_version WHERE live")
        live = [v for (v,) in cur.fetchall()]
        cur.execute("SELECT to_regclass(%s) IS NOT NULL", (VIEW,))
        view_exists = cur.fetchone()[0]
    current = f"version {live[0]}" if live else ("none" if not view_exists else "unknown (view exists, no live row)")
    report.set("Version", f"{version} (`search.{table}`)")
    report.set("Live before", current)
    summary = (f"version {version}: model {row['model']} ({row['dim']} dims), {n} entries, status {row['status']}, "
               f"re-embedded {row['re_embedded']}, finished {row['finished_at']:%Y-%m-%d %H:%M %Z}") if row else ""
    problem = target_problem(row, exists, n, config)
    if not report.check("version can go live", problem is None, problem or summary):
        return
    if live == [version]:
        report.section("Nothing to do", [f"Version {version} is already live."])
        return
    if dry_run:
        report.section("Dry run", [f"Would refresh stock for `search.{table}` and point `{VIEW}` at it "
                                   f"(live now: {current})."])
        return
    print(f"Live now: {current}\nNew:      {summary}")
    if not yes:
        if not sys.stdin.isatty():
            raise SystemExit("not a terminal: pass --yes to confirm the swap")
        if input(f"Make version {version} live? Type 'yes': ").strip().lower() != "yes":
            report.section("Cancelled", ["The user did not confirm; nothing changed."])
            return

    stock.refresh(config, conn, report, table)

    with conn.transaction(), conn.cursor() as cur:
        # DROP + CREATE (not CREATE OR REPLACE): a model change alters the embedding column type
        cur.execute(f"DROP VIEW IF EXISTS {VIEW}")
        cur.execute(f"CREATE VIEW {VIEW} AS SELECT * FROM search.{table}")
        cur.execute("UPDATE search.index_version SET live = (version = %s)", (version,))
    logger.info("swap: %s now reads search.%s", VIEW, table)

    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*), count(*) FILTER (WHERE in_stock) FROM {VIEW}")
        total, in_stock = cur.fetchone()
        cur.execute("SELECT array_agg(version) FROM search.index_version WHERE live")
        now_live = cur.fetchone()[0] or []
        cur.execute("SELECT pg_get_viewdef(%s::regclass)", (VIEW,))
        viewdef = cur.fetchone()[0]
    ok = total == n and now_live == [version] and f"colourway_doc_v{version}" in viewdef
    report.check("live view reads the new version", ok,
                 f"{total} entries ({in_stock} in stock); live versions {now_live}")
    report.set("Live after", f"version {version}")
    rollback = f"`swap --version {live[0]}`" if live else "none (first live version)"
    report.section("Rollback", [f"Previous version: {current}. To go back: {rollback}."])
