"""PURE: Saleor-compatible slugs, value merging (docs/specs/shop_load.md §4.3) and size order.

Saleor makes slugs with Django's ``slugify(unidecode(name))``. Every attribute value and
category name in the catalogue is ASCII (checked by ``plan``), so the NFKD/ASCII fold
below gives the same result as unidecode for this data; ``plan`` reports any non-ASCII
value instead of guessing.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

_NON_WORD = re.compile(r"[^\w\s-]")
_DASH_SPACE = re.compile(r"[-\s]+")
_NUMBER = re.compile(r"^\d+(\.\d+)?$")


def slugify(value: str) -> str:
    """Django ``slugify`` (allow_unicode=False)."""
    value = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode("ascii")
    value = _NON_WORD.sub("", value.lower())
    return _DASH_SPACE.sub("-", value).strip("-_")


@dataclass
class MergedValues:
    """One attribute's values after the merge rule.

    ``names``: slug -> value name (the most frequent spelling; ties: first in sorted order).
    ``of``: every original spelling -> its slug.
    ``groups``: slug -> {spelling: rows} for slugs with more than one spelling.
    """

    names: dict[str, str] = field(default_factory=dict)
    of: dict[str, str] = field(default_factory=dict)
    groups: dict[str, dict[str, int]] = field(default_factory=dict)

    def name_of(self, spelling: str) -> str:
        return self.names[self.of[spelling]]


def merge_values(values: Iterable[str]) -> MergedValues:
    """Group non-empty spellings by slug; count is per occurrence (catalogue rows)."""
    counts = Counter(v for v in values if v != "")
    by_slug: dict[str, dict[str, int]] = {}
    for spelling, n in counts.items():
        by_slug.setdefault(slugify(spelling), {})[spelling] = n
    merged = MergedValues()
    for slug, spellings in by_slug.items():
        best = sorted(spellings.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        merged.names[slug] = best
        for spelling in spellings:
            merged.of[spelling] = slug
        if len(spellings) > 1:
            merged.groups[slug] = dict(sorted(spellings.items()))
    return merged


def size_sort_key(name: str, size_order: list[str]) -> tuple:
    """``size_order`` first (case-insensitive), then numbers ascending, then alphabetical."""
    order = {s.lower(): i for i, s in enumerate(size_order)}
    low = name.strip().lower()
    if low in order:
        return (0, order[low], 0.0, "")
    if _NUMBER.match(low):
        return (1, 0, float(low), "")
    return (2, 0, 0.0, low)
