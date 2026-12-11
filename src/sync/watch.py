"""``watch``: run ``stock`` and ``shop-sync`` on the configured schedule until Ctrl-C (docs/specs/search_index.md §6.4, D-15).

- ``stock`` every ``SEARCH_STOCK_EVERY_MINUTES`` (``.env``; default ``schedule.stock_every_minutes``,
  30, decided 2026-12-11), in this process. Every run is one line in watch's log; a report file is
  written only when stock changed or the run failed (decided 2026-12-11).
- ``shop-sync`` per ``schedule.shop_sync``: ``"nightly"`` at ``schedule.shop_sync_at`` (local time), a
  number of minutes, or ``"off"`` (D-14). It runs as a child process, so the model it may load is freed afterwards, and it writes its
  own report.

A failed run is logged and the loop waits for the next one. Nothing is installed: cron or systemd is
decided at the move to .173.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta

from src.common.settings import REPO_ROOT

logger = logging.getLogger(__name__)



def stock_every_minutes(config: dict, env: dict | None = None) -> int:
    raw = ((env if env is not None else os.environ).get("SEARCH_STOCK_EVERY_MINUTES") or "").strip()
    if not raw:
        return int(config["schedule"]["stock_every_minutes"])
    if not raw.isdigit() or int(raw) < 1:
        raise SystemExit(f"SEARCH_STOCK_EVERY_MINUTES must be a whole number of minutes ≥ 1, got {raw!r}")
    return int(raw)


def next_daily(now: datetime, at: str) -> datetime:
    """PURE. The next time of day ``at`` ("HH:MM") strictly after ``now``."""
    hh, mm = (int(x) for x in at.split(":"))
    t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


def first_shop_sync(sched: dict, now: datetime) -> datetime | None:
    """PURE. When the first shop-sync runs, or None when it is off."""
    mode = sched["shop_sync"]
    if mode == "off":
        return None
    if mode == "nightly":
        return next_daily(now, sched["shop_sync_at"])
    if isinstance(mode, int) and not isinstance(mode, bool) and mode >= 1:
        return now + timedelta(minutes=mode)
    raise SystemExit(f"schedule.shop_sync must be 'nightly', 'off' or a number of minutes ≥ 1, got {mode!r}")


def next_shop_sync(sched: dict, now: datetime) -> datetime:
    mode = sched["shop_sync"]
    return next_daily(now, sched["shop_sync_at"]) if mode == "nightly" else now + timedelta(minutes=mode)


def stock_once(config: dict) -> tuple[bool, bool]:
    """One stock refresh of the live version. Returns (ok, stock changed)."""
    from src.common.logging_setup import run_timestamp
    from src.common.report import SearchReport
    from src.common.settings import require
    from src.sync import stock
    from src.vectordb import connection

    report = SearchReport("stock", timestamp=run_timestamp())
    out = None
    try:
        with connection.connect(require("PRISM_SEARCH_DSN")) as conn:
            out = stock.run(config, conn, report)
    except SystemExit as exc:
        report.problem(str(exc.code))
    except Exception as exc:  # keep watching
        logger.exception("stock refresh failed")
        report.problem(f"{type(exc).__name__}: {exc}")
    changed = bool(out and out["SKUs whose free stock changed"])
    if changed or not report.ok:
        report.write(REPO_ROOT / "reports")
    if out:
        logger.info("stock: %s, %d SKUs changed, %d entries updated, %.1f s", "OK" if report.ok else "PROBLEMS",
                    out["SKUs whose free stock changed"],
                    next(v for k, v in out.items() if k.startswith("entries updated")), out["stock refresh (s)"])
    else:
        logger.error("stock: failed (%s)", "; ".join(report.problems))
    return report.ok, changed


def shop_sync_once() -> bool:
    started = time.monotonic()
    proc = subprocess.run([sys.executable, str(REPO_ROOT / "main.py"), "search", "shop-sync"], cwd=REPO_ROOT, check=False)
    logger.info("shop-sync: %s in %.0f s (its report is in reports/)", "OK" if proc.returncode == 0 else "PROBLEMS",
                time.monotonic() - started)
    return proc.returncode == 0


def run(config: dict, report, *, sleep=time.sleep, now=datetime.now) -> None:
    every = stock_every_minutes(config)
    sched = config["schedule"]
    next_shop = first_shop_sync(sched, now())
    mode = sched["shop_sync"]
    report.set("Stock refresh", f"every {every} min")
    report.set("Shop sync", {"nightly": f"nightly at {sched['shop_sync_at']}", "off": "off"}.get(mode, f"every {mode} min"))
    counts = {"stock runs": 0, "stock runs failed": 0, "stock runs with changes (report written)": 0,
              "shop-sync runs": 0, "shop-sync runs failed": 0}
    next_stock = now()
    logger.info("watch: stock every %d min; shop-sync %s. Ctrl-C stops.", every,
                f"next at {next_shop:%Y-%m-%d %H:%M}" if next_shop else "off")
    try:
        while True:
            if now() >= next_stock:
                ok, changed = stock_once(config)
                counts["stock runs"] += 1
                counts["stock runs failed"] += not ok
                counts["stock runs with changes (report written)"] += changed
                next_stock = now() + timedelta(minutes=every)
            if next_shop and now() >= next_shop:
                ok = shop_sync_once()
                counts["shop-sync runs"] += 1
                counts["shop-sync runs failed"] += not ok
                next_shop = next_shop_sync(sched, now())
                logger.info("watch: next shop-sync at %s", f"{next_shop:%Y-%m-%d %H:%M}")
            due = min(t for t in (next_stock, next_shop) if t)
            sleep(max(1.0, min(30.0, (due - now()).total_seconds())))
    except KeyboardInterrupt:
        logger.info("watch: stopped by Ctrl-C")
    finally:
        for k, v in counts.items():
            report.count(k, v)
