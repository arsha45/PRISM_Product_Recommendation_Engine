"""The embedding cache ``search.embedding_cache``, keyed by (model, content hash) (P-4).

Builds, shop syncs and the model test never embed the same text twice, and an interrupted run resumes.
"""

from __future__ import annotations

import logging
import time

import numpy as np

from src.embeddings.embedder import Embedder
from src.embeddings.memory_guard import wait_for_memory

logger = logging.getLogger(__name__)


def cached(conn, model: str, hashes: list[str]) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {}
    with conn.cursor() as cur:
        for i in range(0, len(hashes), 2000):
            cur.execute("SELECT content_hash, embedding FROM search.embedding_cache "
                        "WHERE model = %s AND content_hash = ANY(%s)", (model, hashes[i:i + 2000]))
            for h, emb in cur.fetchall():
                out[h] = np.asarray(emb, dtype=np.float32)
    return out


def store(conn, model: str, items: list[tuple[str, np.ndarray]]) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany("INSERT INTO search.embedding_cache (model, content_hash, embedding) VALUES (%s, %s, %s) "
                        "ON CONFLICT (model, content_hash) DO NOTHING",
                        [(model, h, v.tolist()) for h, v in items])


def embed_with_cache(conn, embedder: Embedder, hashes: list[str], texts: list[str], titles: list[str],
                     *, chunk: int = 128, batch_size: int = 8, guard: dict | None = None,
                     progress=None) -> tuple[np.ndarray, int, float]:
    """Embeddings in input order. Missing ones are embedded in chunks and stored after each chunk,
    so an interrupted run resumes. ``guard`` (min_free_gb, low_memory_wait_s, low_memory_retries)
    is checked before every chunk. Returns (matrix, newly embedded count, embedding seconds)."""
    have = cached(conn, embedder.name, list(dict.fromkeys(hashes)))
    todo = [i for i, h in enumerate(hashes) if h not in have]
    seen: set[str] = set()
    todo = [i for i in todo if not (hashes[i] in seen or seen.add(hashes[i]))]
    started = time.monotonic()
    for n in range(0, len(todo), chunk):
        part = todo[n:n + chunk]
        if guard:
            wait_for_memory(guard["min_free_gb"], guard["low_memory_wait_s"], guard["low_memory_retries"])
        vecs = embedder.embed_docs([texts[i] for i in part], [titles[i] for i in part], batch_size=batch_size)
        store(conn, embedder.name, [(hashes[i], v) for i, v in zip(part, vecs)])
        have.update({hashes[i]: v for i, v in zip(part, vecs)})
        done = min(n + chunk, len(todo))
        rate = done / max(time.monotonic() - started, 1e-6)
        logger.info("  %s: embedded %d/%d (%.1f/s, ~%.0f min left)", embedder.name, done, len(todo), rate,
                    (len(todo) - done) / rate / 60)
        if progress:
            progress(done, len(todo))
    seconds = time.monotonic() - started
    return np.vstack([have[h] for h in hashes]), len(todo), seconds
