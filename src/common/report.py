"""Run reports in ``reports/``: one markdown file per run.

- ``Report``: the shared building blocks (counts, checks, problems, sections, tables).
- ``ShopLoadReport``: ``reports/phase_2_<step>_<timestamp>.md`` (docs/specs/shop_load.md §2.4).
- ``SearchReport``: ``reports/wp4_<step>_<timestamp>.md`` (docs/specs/search_index.md §3.3), with a
  free header (input SHA-256s, model, index version) and warnings.
"""

from __future__ import annotations

import logging
import subprocess
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)


def repo_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True)
        dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
        return out.stdout.strip() + ("+uncommitted" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _cell(v) -> str:
    return str(v).replace("|", "\\|").replace("\n", " ")


class Report:
    def __init__(self, step: str, *, timestamp: str):
        self.step, self.timestamp = step, timestamp
        self.started = datetime.now(timezone.utc)
        self.counts: dict[str, object] = {}
        self.checks: list[tuple[str, bool, str]] = []
        self.problems: list[str] = []
        self.sections: list[tuple[str, list[str]]] = []

    # building ---------------------------------------------------------
    def count(self, key: str, value) -> None:
        self.counts[key] = value

    def check(self, name: str, ok: bool, detail: str) -> bool:
        self.checks.append((name, bool(ok), detail))
        logger.info("  [%s] %-28s %s", "PASS" if ok else "FAIL", name, detail)
        return ok

    def problem(self, message: str) -> None:
        self.problems.append(message)
        logger.warning("  problem: %s", message)

    def section(self, title: str, lines: list[str]) -> None:
        self.sections.append((title, lines))

    def table(self, title: str, header: list[str], rows: list[list]) -> None:
        lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
        lines += ["| " + " | ".join(_cell(c) for c in r) + " |" for r in rows]
        self.section(title, lines)

    @property
    def ok(self) -> bool:
        return not self.problems and all(c[1] for c in self.checks)



class ShopLoadReport(Report):
    def __init__(self, step: str, *, apply: bool, scope: str, source_commit: str,
                 catalog_sha256: str, timestamp: str):
        super().__init__(step, timestamp=timestamp)
        self.apply, self.scope = apply, scope
        self.source_commit, self.catalog_sha256 = source_commit, catalog_sha256

    def write(self, directory: str | Path = "reports") -> Path:
        elapsed = (datetime.now(timezone.utc) - self.started).total_seconds()
        out = [
            f"# Phase 2: {self.step} ({'apply' if self.apply else 'dry run'})", "",
            "| Item | Value |", "|---|---|",
            f"| Started (UTC) | {self.started:%Y-%m-%d %H:%M:%S} |",
            f"| Duration | {elapsed:.0f} s |",
            f"| Mode | {'apply' if self.apply else 'dry run (nothing written)'} |",
            f"| Scope | {_cell(self.scope)} |",
            f"| Repo commit | `{repo_commit()}` |",
            f"| Dataset commit | `{self.source_commit}` |",
            f"| catalog.csv SHA-256 | `{self.catalog_sha256}` |",
            f"| Result | {'OK' if self.ok else 'PROBLEMS'} |", "",
        ]
        if self.counts:
            out += ["## Counts", "", "| What | Count |", "|---|---|"]
            out += [f"| {_cell(k)} | {_cell(v)} |" for k, v in self.counts.items()] + [""]
        if self.checks:
            out += ["## Checks", "", "| Check | Result | Detail |", "|---|---|---|"]
            out += [f"| {_cell(n)} | {'PASS' if ok else 'FAIL'} | {_cell(d)} |" for n, ok, d in self.checks] + [""]
        out += ["## Problems", ""] + ([f"- {_cell(p)}" for p in self.problems] or ["None."]) + [""]
        for title, lines in self.sections:
            out += [f"## {title}", ""] + lines + [""]
        path = Path(directory) / f"phase_2_{self.step}_{self.timestamp}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(out), encoding="utf-8")
        logger.info("Report: %s", path)
        return path


class SearchReport(Report):
    def __init__(self, step: str, *, dry_run: bool = False, timestamp: str):
        super().__init__(step, timestamp=timestamp)
        self.dry_run = dry_run
        self.header: dict[str, str] = {}
        self.warnings: list[str] = []

    def set(self, key: str, value) -> None:
        """A header row (input SHA-256s, model, index version…)."""
        self.header[key] = str(value)

    def warn(self, message: str) -> None:
        """Worth knowing, does not fail the run."""
        self.warnings.append(message)
        logger.warning("  warning: %s", message)

    def write(self, directory: str | Path = "reports") -> Path:
        elapsed = (datetime.now(timezone.utc) - self.started).total_seconds()
        out = [
            f"# WP4: {self.step}{' (dry run)' if self.dry_run else ''}", "",
            "| Item | Value |", "|---|---|",
            f"| Started (UTC) | {self.started:%Y-%m-%d %H:%M:%S} |",
            f"| Duration | {elapsed:.0f} s |",
            f"| Mode | {'dry run (nothing written)' if self.dry_run else 'normal'} |",
            f"| Repo commit | `{repo_commit()}` |",
        ]
        out += [f"| {_cell(k)} | {_cell(v)} |" for k, v in self.header.items()]
        out += [f"| Result | {'OK' if self.ok else 'PROBLEMS'} |", ""]
        if self.counts:
            out += ["## Counts", "", "| What | Count |", "|---|---|"]
            out += [f"| {_cell(k)} | {_cell(v)} |" for k, v in self.counts.items()] + [""]
        if self.checks:
            out += ["## Checks", "", "| Check | Result | Detail |", "|---|---|---|"]
            out += [f"| {_cell(n)} | {'PASS' if ok else 'FAIL'} | {_cell(d)} |" for n, ok, d in self.checks] + [""]
        out += ["## Problems", ""] + ([f"- {_cell(p)}" for p in self.problems] or ["None."]) + [""]
        if self.warnings:
            out += ["## Warnings", ""] + [f"- {_cell(w)}" for w in self.warnings] + [""]
        for title, lines in self.sections:
            out += [f"## {title}", ""] + lines + [""]
        path = Path(directory) / f"wp4_{self.step}_{self.timestamp}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(out), encoding="utf-8")
        logger.info("Report: %s", path)
        return path
