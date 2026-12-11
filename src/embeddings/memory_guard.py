"""Keep model runs gentle on the 16 GB machine (docs/specs/search_index.md §7.2): pause or stop cleanly when
free RAM runs low, and run at the lowest CPU and disk priority."""

from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)


def mem_available_gb() -> float:
    try:
        for line in open("/proc/meminfo", encoding="ascii"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024 / 1024
    except OSError:
        pass
    return float("inf")


class LowMemory(RuntimeError):
    pass


def wait_for_memory(min_free_gb: float, wait_s: float, retries: int, *, available=mem_available_gb,
                    sleep=time.sleep) -> None:
    """Pause while less than ``min_free_gb`` RAM is available; give up after ``retries`` waits.
    Protects the desktop: stopping is safe because finished chunks are already cached."""
    for attempt in range(retries + 1):
        free = available()
        if free >= min_free_gb:
            return
        if attempt == retries:
            break
        logger.warning("  only %.1f GB RAM available (< %.1f GB): pausing %.0fs (%d/%d)", free, min_free_gb,
                       wait_s, attempt + 1, retries)
        sleep(wait_s)
    raise LowMemory(f"RAM stayed below {min_free_gb} GB; stopped safely (finished chunks are cached, re-run to resume)")


def be_gentle() -> None:
    """Lowest CPU and disk priority, so the desktop stays responsive."""
    import os
    import subprocess
    try:
        os.nice(19)
    except OSError:
        pass
    subprocess.run(["ionice", "-c3", "-p", str(os.getpid())], capture_output=True)
