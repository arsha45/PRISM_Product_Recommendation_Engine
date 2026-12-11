"""``build``: a new index version ``search.colourway_doc_v<N>`` (docs/specs/search_index.md §6.1, §9).

1. ``gather``: check inputs, read the Saleor ``women`` channel in full (public API, no token) and Odoo
   free stock (read-only session), and assemble what the shop holds now: catalogue entries without
   archived SKUs, plus products and SKUs added in Odoo (D-6). ``documents/desired_state.py``;
   ``shop-sync`` and ``verify`` use the same function.
2. Take embeddings from the cache, embed only the missing ones.
3. Write ``search.variant_stock``, the shop rows of ``search.id_map``, the version table and its
   indexes; record it in ``search.index_version``.
4. Run the §9 checks and the P-6 gate against the new version (``index_checks.py``).

The live view is never touched: ``swap`` does that after the user's OK. Writes only to the local
``PRISM_Product_Search`` database. With ``--dry-run`` it reads everything, reports how many entries
would be embedded and writes nothing (no model is loaded).
"""

from __future__ import annotations

import logging
import time

from src.documents.desired_state import gather, is_mens
from src.embeddings import cache
from src.embeddings.embedder import Embedder
from src.embeddings.memory_guard import be_gentle, wait_for_memory
from src.vectordb.versions import next_version
from src.vectordb.writes import write_shop_id_map, write_stock, write_version

logger = logging.getLogger(__name__)


def run(config: dict, conn, report, *, dry_run: bool = False) -> None:
    from src.evaluation.index_checks import check_index

    be_gentle()
    model = config["model"]
    if not model:
        raise SystemExit("config.json `model` is empty: pick a model first (model-test)")
    spec = config["models"][model]
    report.set("Model", f"{model} (`{spec['hf_id']}`, {spec['dim']} dims)")
    state = gather(config, conn, report, model=model)
    if state is None:
        return
    docs = state.docs

    hashes = [d.hash for d in docs]
    cached = cache.cached(conn, model, list(dict.fromkeys(hashes)))
    to_embed = len({h for h in hashes if h not in cached})
    report.count("entries to embed (not in cache)", to_embed)
    mens_products = sorted({(d.entry.product_id, d.name) for d in docs
                            if is_mens(d.name, d.entry.fields.get("product_type", ""))})
    report.count("men's products (indexed, listed below)", len(mens_products))
    report.section("Men's products in the women channel (fix in Odoo later)",
                   [f"- {n} (`{p}`)" for p, n in mens_products])
    if dry_run:
        report.section("Dry run", ["Nothing written, no model loaded. A real build would embed "
                                   f"{to_embed} entries and write a new version table."])
        return

    version = next_version(conn)
    table = f"colourway_doc_v{version}"
    report.set("Version", f"{version} (`search.{table}`)")
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO search.index_version (version, model, dim, template_version, schema_hash,
                         catalog_sha256, id_map_sha256, started_at, status)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, now(), 'building')""",
                    (version, model, spec["dim"], config["entry_text"]["template_version"], state.schema_sha,
                     state.catalog_sha, state.id_map_sha))
    try:
        t0 = time.monotonic()
        sku_doc = {s: d.entry.doc_id for d in docs for s in d.entry.codes}
        write_stock(conn, state.stock, sku_doc, state.shop.sku_size)
        report.count("shop SKUs written to search.id_map (source 'shop')", write_shop_id_map(conn, docs, state.variants))
        stock_s = state.stock_read_s + time.monotonic() - t0
        rt = config["runtime"]
        wait_for_memory(min_free_gb=rt["min_free_gb"], wait_s=rt["low_memory_wait_s"],
                            retries=rt["low_memory_retries"])
        embedder = Embedder(model, spec, threads=rt["threads"])
        guard = {k: rt[k] for k in ("min_free_gb", "low_memory_wait_s", "low_memory_retries")}
        matrix, new, _ = cache.embed_with_cache(conn, embedder, hashes, [d.text for d in docs], [d.name for d in docs],
                                              chunk=rt["chunk"], batch_size=rt["batch_size"], guard=guard)
        report.count("entries embedded now", new)
        t0 = time.monotonic()
        write_version(conn, table, docs, matrix, model, state.schema_sha, config["build"], spec["dim"])
        report.count("version table write + indexes (s)", round(time.monotonic() - t0, 1))
        report.count("Odoo stock read + write (s)", round(stock_s, 1))
        passed = check_index(config, conn, report, f"search.{table}", state, embedder, strict=True,
                             stock_seconds=stock_s)
        status = "built" if passed and report.ok else "failed checks"
        with conn.cursor() as cur:
            cur.execute("UPDATE search.index_version SET docs = %s, re_embedded = %s, finished_at = now(), status = %s "
                        "WHERE version = %s", (len(docs), new, status, version))
        report.set("Status", status)
        report.section("Next", [f"Version {version} is **not live**. `swap --version {version}` makes it live "
                                "(asks first)." if status == "built" else "Fix the problems, then build again."])
    except Exception:
        with conn.cursor() as cur:
            cur.execute("UPDATE search.index_version SET finished_at = now(), status = 'failed' WHERE version = %s",
                        (version,))
        raise
