"""``verify``: every §9 check against the live version, read-only (docs/specs/search_index.md §9).

Reads the inputs, the Saleor ``women`` channel and Odoo stock exactly as ``build`` does (``gather``),
then runs ``index_checks.check_index`` on the live table. Differences from the shop since the last
``shop-sync`` are warnings (drift), not failures. Loads the model for the query smoke test and the
P-6 gate. Writes nothing.
"""

from __future__ import annotations

import logging

from src.embeddings.embedder import Embedder
from src.embeddings.memory_guard import be_gentle, wait_for_memory
from src.vectordb import versions

logger = logging.getLogger(__name__)


def run(config: dict, conn, report) -> None:
    from src.documents.desired_state import gather
    from src.evaluation.index_checks import check_index

    be_gentle()
    live = versions.live_version(conn)
    if live is None:
        raise SystemExit("no live index version: build and swap first")
    version, model, table = live
    report.set("Live version", f"{version} (`search.{table}`, {model})")
    if model != config["model"]:
        report.problem(f"the live version was built with {model}, config.json `model` is {config['model']}")
        return
    state = gather(config, conn, report, model=model)
    if state is None:
        return
    rt = config["runtime"]
    wait_for_memory(rt["min_free_gb"], rt["low_memory_wait_s"], rt["low_memory_retries"])
    embedder = Embedder(model, config["models"][model], threads=rt["threads"])
    check_index(config, conn, report, f"search.{table}", state, embedder, strict=False,
                stock_seconds=state.stock_read_s)
