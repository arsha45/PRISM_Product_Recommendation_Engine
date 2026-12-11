"""Embedding models on CPU (docs/specs/search_index.md §3.5). The cache is in ``cache.py``.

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
