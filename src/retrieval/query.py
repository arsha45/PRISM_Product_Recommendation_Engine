"""The ``query`` command: try searches on the live index from the terminal (docs/specs/search_index.md §8).

- A 15-digit query is a SKU: exact lookup on ``codes``.
- Otherwise the hybrid search (``search.py``): hard filters inside every list, dense + full text (+ the
  name list when full text is short), RRF, then one card per product (``cards.py``).

Several queries run after one model load; with no text it opens a ``search>`` prompt. Read-only.
"""

from __future__ import annotations

import time

import numpy as np

from src.retrieval.cards import collapse, format_cards
from src.retrieval.filters import clean_filters
from src.retrieval.search import SKU, lookup_sku, search


def run(config: dict, conn, report, *, texts: list[str], filters_json: str | None, mode: str = "hybrid",
        limit: int = 10, include_out_of_stock: bool = False, prompt=input) -> None:
    import json
    import sys

    from src.embeddings.embedder import Embedder
    from src.embeddings.memory_guard import wait_for_memory
    from src.vectordb import versions

    live = versions.live_version(conn)
    if live is None:
        raise SystemExit("no live index version: build and swap first")
    version, model, table = live
    if model != config["model"]:
        raise SystemExit(f"the live version uses {model}, config.json `model` is {config['model']}")
    report.set("Live version", f"{version} (`search.{table}`, {model})")
    schema = json.loads(open(config["attribute_schema"], encoding="utf-8").read())
    try:
        raw = json.loads(filters_json) if filters_json else {}
    except ValueError as exc:
        raise SystemExit(f"--filters is not valid JSON: {exc}")
    filters, warnings = clean_filters(raw, schema, config["entry_text"]["filter_columns"])
    for w in warnings:
        report.warn(w)
    report.set("Mode", mode + (", including out-of-stock" if include_out_of_stock else ""))
    report.set("Filters", json.dumps(filters, ensure_ascii=False) if filters else "none")
    holder: dict = {}

    def embed(text: str) -> tuple[np.ndarray, float]:
        if "e" not in holder:
            rt = config["runtime"]
            wait_for_memory(rt["min_free_gb"], rt["low_memory_wait_s"], rt["low_memory_retries"])
            print(f"loading {model} …", flush=True)
            holder["e"] = Embedder(model, config["models"][model], threads=rt["threads"])
        t0 = time.monotonic()
        vec = holder["e"].embed_query(text)
        return vec, (time.monotonic() - t0) * 1000

    def one(text: str) -> None:
        text = text.strip()
        if not text:
            return
        if SKU.fullmatch(text):
            res = lookup_sku(conn, text)
        else:
            vec, ms = (None, 0.0) if mode == "lexical" else embed(text)
            res = search(conn, text, vec, filters, config["retrieval"], mode=mode,
                         include_out_of_stock=include_out_of_stock)
            res.embed_ms = ms
        cards = collapse(res.rows)[:limit]
        lines = format_cards(text, res, cards, mode)
        print("\n".join(lines) + "\n", flush=True)
        report.section(f"Query: {text}", ["```"] + lines + ["```"])
        report.count(f"\"{text}\": SQL ms", round(res.sql_ms))

    if texts:
        for t in texts:
            one(t)
    elif sys.stdin.isatty():
        print("Type a search (or a 15-digit SKU); empty line or Ctrl-D quits.")
        while True:
            try:
                line = prompt("search> ")
            except EOFError:
                break
            if not line.strip():
                break
            one(line)
    else:
        raise SystemExit("give one or more queries, or run `query` in a terminal for the prompt")
