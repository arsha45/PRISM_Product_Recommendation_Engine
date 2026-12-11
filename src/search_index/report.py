"""Run reports: ``reports/wp4_<step>_<timestamp>.md`` (wp4_index.md §3.3).

Same building blocks as the Phase 2 report (counts, checks, problems, sections), with the
WP4 header: input SHA-256s, model and index version.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from src.loader.report import Report as _BaseReport
from src.loader.report import _cell, repo_commit

logger = logging.getLogger(__name__)


class Report(_BaseReport):
    def __init__(self, step: str, *, dry_run: bool = False, timestamp: str):
        super().__init__(step, apply=not dry_run, scope="", source_commit="", catalog_sha256="",
                         timestamp=timestamp)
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
