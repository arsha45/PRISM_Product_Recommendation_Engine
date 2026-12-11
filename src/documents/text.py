"""Embedded text, keyword parts and content hash of a search entry (docs/specs/search_index.md §5.2). PURE."""

from __future__ import annotations

import hashlib

ATTR_LINE = ["material", "length", "fit", "style", "pattern", "silhouette", "season", "closure"]
LABELS = {"material": "Material", "length": "Length", "fit": "Fit", "style": "Style", "pattern": "Pattern",
          "silhouette": "Silhouette", "season": "Season", "closure": "Closure", "best_for": "Best for",
          "care": "Care", "product_type": "Type", "category": "Category", "color": "Colour"}


def _sentence(label: str, value: str) -> str:
    value = value.strip().rstrip(".")
    return f"{label}: {value}." if value else ""


def embed_text(fields: dict[str, str], embed_fields: list[str]) -> str:
    """One line per group, empty fields left out, in the §5.2 layout. ``fields`` holds the
    entry's values (``color`` is the colourway's colour). Only fields in ``embed_fields`` appear,
    so removing ``description`` there gives the without-description variant."""
    use = set(embed_fields)
    get = lambda k: (fields.get(k) or "").strip() if k in use else ""   # noqa: E731
    lines = [get("title")]
    lines.append(" ".join(s for s in (_sentence("Type", get("product_type")), _sentence("Category", get("category")),
                                      _sentence("Colour", get("color"))) if s))
    if get("ai_summary"):
        lines.append(f"Summary: {get('ai_summary')}")
    if get("description"):
        lines.append(f"Description: {get('description')}")
    lines.append(" ".join(s for s in (_sentence(LABELS[k], get(k)) for k in ATTR_LINE) if s))
    lines.append(" ".join(s for s in (_sentence("Best for", get("best_for")), _sentence("Care", get("care"))) if s))
    if get("tags"):
        lines.append(f"Tags: {get('tags')}")
    return "\n".join(line for line in lines if line)


def lexical_parts(fields: dict[str, str], lexical: dict[str, list[str]]) -> dict[str, str]:
    """Weight → text for ``setweight(to_tsvector('english', …), weight)``."""
    return {w: " ".join((fields.get(k) or "").strip() for k in keys if (fields.get(k) or "").strip())
            for w, keys in lexical.items()}


def content_hash(template_version: int, model: str, text: str) -> str:
    """SHA-256 of (template version, model, embedded text). Price and stock are not in it."""
    return hashlib.sha256(f"{template_version}\x1f{model}\x1f{text}".encode("utf-8")).hexdigest()
