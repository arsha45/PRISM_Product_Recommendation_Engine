"""Embedding models on CPU, and the embedding cache (wp4_index.md §3.5, P-4).

Prefixes are prepended here (not through sentence-transformers prompts) so that a document
prefix can carry the product title (``title: {title} | text: ``). Embeddings are L2-normalised.
"""

from __future__ import annotations

import logging
import os
import time

import numpy as np

logger = logging.getLogger(__name__)

MAX_SEQ = 1024   # entries are ≤ ~500 tokens; caps memory for 8k-context models


class Embedder:
    def __init__(self, name: str, spec: dict, *, threads: int | None = None):
        import torch
        from sentence_transformers import SentenceTransformer

        torch.set_num_threads(threads or os.cpu_count() or 4)
        self.name, self.spec = name, spec
        kwargs = {}
        if spec.get("dtype") == "float32":
            kwargs["model_kwargs"] = {"torch_dtype": torch.float32}
        started = time.monotonic()
        self.model = SentenceTransformer(spec["hf_id"], device="cpu", **kwargs)
        self.model.max_seq_length = min(MAX_SEQ, spec.get("max_tokens", MAX_SEQ))
        self.load_seconds = time.monotonic() - started
        dim = self.model.get_sentence_embedding_dimension()
        if dim != spec["dim"]:
            raise RuntimeError(f"{name}: model dimension {dim} != config {spec['dim']}")
        logger.info("model %s loaded in %.0fs (dim %d, max_seq %d)", name, self.load_seconds, dim,
                    self.model.max_seq_length)

    def doc_inputs(self, texts: list[str], titles: list[str]) -> list[str]:
        prefix = self.spec.get("doc_prefix", "")
        if "{title}" in prefix:
            return [prefix.format(title=t.replace("|", "/")) + x for x, t in zip(texts, titles)]
        return [prefix + x for x in texts]

    def embed_docs(self, texts: list[str], titles: list[str], batch_size: int = 16) -> np.ndarray:
        return self.model.encode(self.doc_inputs(texts, titles), batch_size=batch_size,
                                 normalize_embeddings=True, convert_to_numpy=True,
                                 show_progress_bar=False).astype(np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return self.model.encode([self.spec.get("query_prefix", "") + text], normalize_embeddings=True,
                                 convert_to_numpy=True, show_progress_bar=False)[0].astype(np.float32)


# ------------------------------------------------------------------ cache (search.embedding_cache)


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
