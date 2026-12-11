"""Ranking metrics and the in-memory fusion used by the model test and the P-6 gate (docs/specs/search_index.md §7.2).
PURE.

Relevance is per product (the card level): rankings of entries are collapsed to products first.
"""

from __future__ import annotations

import math


def cap_per_product(docs: list[str], doc_product: dict[str, str], max_per: int) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for d in docs:
        p = doc_product[d]
        if seen.get(p, 0) < max_per:
            seen[p] = seen.get(p, 0) + 1
            out.append(d)
    return out


def rrf(lists: list[list[str]], k: int = 60) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for lst in lists:
        for rank, d in enumerate(lst, start=1):
            scores[d] = scores.get(d, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


def collapse(docs: list[str], doc_product: dict[str, str]) -> list[str]:
    """Doc ranking → product ranking (best colourway wins)."""
    seen, out = set(), []
    for d in docs:
        p = doc_product[d]
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def ndcg_at(ranked: list[str], grades: dict[str, int], k: int = 10) -> float:
    gain = lambda g: (2 ** g) - 1   # noqa: E731
    dcg = sum(gain(grades.get(p, 0)) / math.log2(i + 2) for i, p in enumerate(ranked[:k]))
    ideal = sorted(grades.values(), reverse=True)[:k]
    idcg = sum(gain(g) / math.log2(i + 2) for i, g in enumerate(ideal))
    return dcg / idcg if idcg else 0.0


def recall_capped(ranked: list[str], grades: dict[str, int], k: int = 50) -> float:
    rel = {p for p, g in grades.items() if g >= 1}
    if not rel:
        return 0.0
    return len(rel & set(ranked[:k])) / min(k, len(rel))


def mrr_at(ranked: list[str], grades: dict[str, int], k: int = 10) -> float:
    for i, p in enumerate(ranked[:k], start=1):
        if grades.get(p, 0) == 2:
            return 1.0 / i
    return 0.0


def score(ranked: list[str], grades: dict[str, int]) -> dict[str, float]:
    return {"ndcg10": ndcg_at(ranked, grades), "recall50": recall_capped(ranked, grades),
            "mrr10": mrr_at(ranked, grades)}
