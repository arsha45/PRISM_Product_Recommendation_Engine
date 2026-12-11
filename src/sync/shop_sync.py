"""``shop-sync``: bring the live index in line with the Saleor ``women`` channel (docs/specs/search_index.md §6.3).

1. ``gather`` (shared with ``build`` and ``verify``): what the shop holds now, plus Odoo free stock.
2. Compare with the live version table: entries to add (new products or colours), update (renamed:
   re-embedded; price, sizes, image or ids changed: fields only) and delete (no SKU left in the shop).
3. Embed only texts missing from the embedding cache (the model is loaded only then).
4. In one transaction: delete and re-insert the changed entries, replace ``search.variant_stock`` and
   the shop rows of ``search.id_map``, recompute stock, update the version's entry count.

The report also lists, without changing anything: Odoo vs Saleor price mismatches per SKU (P-8, the
visible symptom of OQ-10) and filter values of new products that are not in the schema (P-9).
``--dry-run`` reads and reports only. Writes only to the local ``PRISM_Product_Search`` database.
"""

from __future__ import annotations

import logging
import os
import time

import numpy as np

from src.clients import odoo_readonly
from src.documents.desired_state import gather
from src.embeddings import cache
from src.embeddings.embedder import Embedder
from src.embeddings.memory_guard import be_gentle, wait_for_memory
from src.evaluation.index_checks import LABELS, TABLE_COLUMNS, compare_to_shop
from src.sync import stock
from src.vectordb import versions
from src.vectordb.writes import insert_rows, write_shop_id_map, write_stock

logger = logging.getLogger(__name__)


def price_mismatches(docs, variants, sku_size: dict[str, str], odoo: dict[str, float]) -> list[tuple]:
    """PURE. (sku, name, size, Saleor price, Odoo price) where they differ by more than half a paisa."""
    out = []
    for d in docs:
        for sku in d.entry.codes:
            v = variants.get(sku)
            if v and v.price is not None and sku in odoo and abs(v.price - odoo[sku]) > 0.005:
                out.append((sku, d.name, sku_size.get(sku, ""), v.price, odoo[sku]))
    return out


def run(config: dict, conn, report, *, dry_run: bool = False) -> None:

    be_gentle()
    live = versions.live_version(conn)
    if live is None:
        raise SystemExit("no live index version: build and swap first")
    version, live_model, table = live
    report.set("Live version", f"{version} (`search.{table}`, {live_model})")
    if live_model != config["model"]:
        report.problem(f"the live version was built with {live_model}, config.json `model` is {config['model']}: "
                       "run `build` and `swap` instead")
        return
    state = gather(config, conn, report, model=live_model)
    if state is None:
        return
    docs = {d.entry.doc_id: d for d in state.docs}
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(TABLE_COLUMNS)} FROM search.{table}")
        rows = {r[0]: dict(zip(TABLE_COLUMNS, r)) for r in cur.fetchall()}

    diff = compare_to_shop(rows, docs)
    removed = diff["extra"]
    to_write = sorted(set().union(*(diff[k] for k in ("missing", "text", "price", "sizes", "image", "other"))))
    for kind, ids in diff.items():
        report.count(f"entries: {LABELS[kind]}", len(ids))
    names = {**{d: rows[d]["name"] for d in rows}, **{d: docs[d].name for d in docs}}
    for kind, ids in diff.items():
        if ids:
            report.section(f"Entries: {LABELS[kind]} (first 30)",
                           [f"- `{d}`: {names[d]}" + (f" (was \"{rows[d]['name']}\")"
                                                      if kind == "text" and d in rows and rows[d]["name"] != names[d]
                                                      else "") for d in ids[:30]])
    limit = config["shop_sync"]["max_removed_share"]
    if len(removed) > limit * max(1, len(rows)):
        report.problem(f"{len(removed)} of {len(rows)} live entries would be deleted, more than "
                       f"shop_sync.max_removed_share ({limit:.0%}). Stopped without writing.")
        return

    # P-8: Odoo vs Saleor price per SKU (report only; OQ-10 stays open)
    oconn = odoo_readonly.connect(os.environ["ODOO_RO_DSN"])
    try:
        odoo_prices = odoo_readonly.variant_prices(oconn, config["odoo"]["women_categ_id"])
    finally:
        oconn.close()
    mism = price_mismatches(state.docs, state.variants, state.shop.sku_size, odoo_prices)
    report.count("SKUs whose Odoo price differs from Saleor (P-8, not changed)", len(mism))
    if mism:
        report.table("Odoo vs Saleor price mismatches (first 50; OQ-10)", ["SKU", "Product", "Size", "Saleor ₹", "Odoo ₹"],
                     [[s, n, z, f"{a:,.2f}", f"{b:,.2f}"] for s, n, z, a, b in mism[:50]])

    if dry_run:
        report.section("Dry run", [f"Nothing written, no model loaded. A real run would write {len(to_write)} entries "
                                   f"and delete {len(removed)}."])
        return
    if not to_write and not removed:
        report.section("Nothing to change", ["The live index matches the shop."])
        return

    write_docs = [docs[d] for d in to_write]
    hashes = [d.hash for d in write_docs]
    have = cache.cached(conn, live_model, list(dict.fromkeys(hashes)))
    new = 0
    if all(h in have for h in hashes):
        matrix = np.vstack([have[h] for h in hashes]) if hashes else np.zeros((0, 1), dtype=np.float32)
    else:
        rt = config["runtime"]
        wait_for_memory(min_free_gb=rt["min_free_gb"], wait_s=rt["low_memory_wait_s"],
                            retries=rt["low_memory_retries"])
        embedder = Embedder(live_model, config["models"][live_model], threads=rt["threads"])
        guard = {k: rt[k] for k in ("min_free_gb", "low_memory_wait_s", "low_memory_retries")}
        matrix, new, _ = cache.embed_with_cache(conn, embedder, hashes, [d.text for d in write_docs],
                                              [d.name for d in write_docs], chunk=rt["chunk"],
                                              batch_size=rt["batch_size"], guard=guard)
        del embedder
    report.count("entries embedded now", new)

    t0 = time.monotonic()
    sku_doc = {s: d.entry.doc_id for d in state.docs for s in d.entry.codes}
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(f"DELETE FROM search.{table} WHERE doc_id = ANY(%s)", (removed + to_write,))
            if write_docs:
                insert_rows(cur, table, write_docs, matrix, live_model, state.schema_sha)
        write_stock(conn, state.stock, sku_doc, state.shop.sku_size)
        shop_rows = write_shop_id_map(conn, state.docs, state.variants)
        stock.recompute(conn, table, None)
        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM search.{table}")
            total = cur.fetchone()[0]
            cur.execute("UPDATE search.index_version SET docs = %s WHERE version = %s", (total, version))
    report.count("entries written (added or updated)", len(to_write))
    report.count("entries deleted", len(removed))
    report.count("shop SKUs in search.id_map (source 'shop')", shop_rows)
    report.count("live entries after", total)
    report.count("write (s)", round(time.monotonic() - t0, 1))
    report.check("live index matches the shop", total == len(docs), f"{total} entries, shop implies {len(docs)}")
    logger.info("shop-sync: %d written, %d deleted, %d embedded; %d live entries", len(to_write), len(removed), new,
                total)
