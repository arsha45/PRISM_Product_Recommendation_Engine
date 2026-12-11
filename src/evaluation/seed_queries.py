"""Test queries for the model test: rules → graded correct products (docs/specs/search_index.md §7.1, D-13).

Each query in ``evals/seed_queries/queries.json`` has a ``rule_2`` (exactly what was asked,
grade 2) and optionally a ``rule_1`` (close, grade 1), plus hard ``filters`` (price, size) that
WP6 would pull out of the sentence. A rule is checked against every product + colour
(colourway); a product's grade is the best grade of its colourways. PURE: no I/O here except
:func:`load_colourways`, which reads ``catalog.csv``.

Rule keys (all must hold):
- ``<field>``: list, any value equals one of the field's comma-separated values (lower case)
- ``<field>~``: list, any value is a substring of the field (lower case)
- ``color_family``: list of family names from the file's ``colour_families``
- ``text~``: substring of title + summary + description + tags + best_for
- ``handle``: list of product handles
- ``any_of``: list of rules, at least one holds; ``all_of``: list of rules, all hold;
  ``not``: a rule that must not hold
Filters: ``price_inr`` {"$lte": n, "$gte": n} on the colourway's lowest price; ``sizes``: list,
the colourway is offered in one of them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

SEED_DIR = Path("evals/seed_queries")   # queries.json (reviewed rules), relevant.json, queries_review.md

MULTI = ",;"
TEXT_FIELDS = ("title", "ai_summary", "description", "tags", "best_for")


def _split(value: str) -> set[str]:
    out = {value.strip().lower()}
    for sep in MULTI:
        out = {p.strip() for v in out for p in v.split(sep)}
    return {v for v in out if v}


@dataclass
class Colourway:
    product_id: str
    handle: str
    title: str
    color: str
    fields: dict[str, str]                       # product-level text fields
    sizes: set[str] = field(default_factory=set)
    prices: list[float] = field(default_factory=list)

    @property
    def min_price(self) -> float:
        return min(self.prices) if self.prices else float("inf")

    def value(self, name: str) -> str:
        if name == "color":
            return self.color
        if name == "title":
            return self.title
        return self.fields.get(name, "")


def load_colourways(path: str | Path) -> list[Colourway]:
    from src.common.files import read_csv
    df = read_csv(path)
    out: dict[tuple[str, str], Colourway] = {}
    keep = [c for c in df.columns if c not in ("sku", "size", "price_usd", "price_inr", "color",
                                                "image_url", "image_urls", "source_url")]
    for row in df.to_dict("records"):
        key = (row["product_id"], row["color"].lower())
        cw = out.get(key)
        if cw is None:
            cw = out[key] = Colourway(row["product_id"], row["handle"], row["title"], row["color"],
                                      {c: row[c] for c in keep})
        cw.sizes.add(row["size"].strip().lower())
        if row["price_inr"]:
            cw.prices.append(float(row["price_inr"]))
    return list(out.values())


def matches(rule: dict, cw: Colourway, families: dict[str, list[str]]) -> bool:
    for key, want in rule.items():
        if key == "any_of":
            if not any(matches(r, cw, families) for r in want):
                return False
        elif key == "all_of":
            if not all(matches(r, cw, families) for r in want):
                return False
        elif key == "not":
            if matches(want, cw, families):
                return False
        elif key == "handle":
            if cw.handle not in want:
                return False
        elif key == "color_family":
            colours = {c.lower() for fam in want for c in families[fam]}
            if cw.color.strip().lower() not in colours:
                return False
        elif key == "text~":
            blob = " ".join(cw.value(f) for f in TEXT_FIELDS).lower()
            if not any(w.lower() in blob for w in want):
                return False
        elif key.endswith("~"):
            text = cw.value(key[:-1]).lower()
            if not any(w.lower() in text for w in want):
                return False
        else:
            if not _split(cw.value(key)) & {w.lower() for w in want}:
                return False
    return True


def passes_filters(filters: dict, cw: Colourway) -> bool:
    price = filters.get("price_inr")
    if price:
        if "$lte" in price and not cw.min_price <= price["$lte"]:
            return False
        if "$gte" in price and not cw.min_price >= price["$gte"]:
            return False
    sizes = filters.get("sizes")
    if sizes and not cw.sizes & {s.lower() for s in sizes}:
        return False
    return True


def resolve(query: dict, colourways: list[Colourway], families: dict[str, list[str]]) -> dict[str, int]:
    """product_id -> grade (2 or 1) for one query. Empty for no-match queries."""
    grades: dict[str, int] = {}
    rule_2, rule_1 = query.get("rule_2"), query.get("rule_1")
    filters = query.get("filters") or {}
    if not rule_2:
        return grades
    for cw in colourways:
        if not passes_filters(filters, cw):
            continue
        if matches(rule_2, cw, families):
            grades[cw.product_id] = 2
        elif rule_1 and matches(rule_1, cw, families) and grades.get(cw.product_id, 0) < 1:
            grades[cw.product_id] = 1
    return grades


def check_families(families: dict[str, list[str]], colourways: list[Colourway]) -> list[str]:
    """Family colours that no colourway uses (likely typos)."""
    used = {cw.color.strip().lower() for cw in colourways}
    return [f"{fam}: {c}" for fam, cols in families.items() for c in cols if c.lower() not in used]


# ------------------------------------------------------------------ resolve-queries step


def _rule_text(rule) -> str:
    import json
    return "—" if not rule else json.dumps(rule, ensure_ascii=False)


def run_resolve(config: dict, report, *, directory: str | Path = SEED_DIR, dry_run: bool = False) -> None:
    """queries.json → relevant.json + queries_review.md (no database, no network)."""
    import json
    import random

    folder = Path(directory)
    spec = json.loads((folder / "queries.json").read_text(encoding="utf-8"))
    families = spec["colour_families"]
    colourways = load_colourways(config["catalog"])
    by_product: dict[str, Colourway] = {}
    for cw in colourways:
        by_product.setdefault(cw.product_id, cw)
    for miss in check_families(families, colourways):
        report.warn(f"colour family value not used by any colourway: {miss}")

    ids = [q["id"] for q in spec["queries"]]
    report.check("query ids unique", len(ids) == len(set(ids)), f"{len(ids)} queries")
    relevant: dict[str, dict[str, int]] = {}
    review = ["# WP4 model test: test queries for review", "",
              "Generated by `python main.py search resolve-queries` from `queries.json`. "
              "Edit the rules there and re-run; never edit this file.", "",
              spec["grading"], "",
              "| Query | Slice | Filters | Exact (2) | Close (1) |", "|---|---|---|---|---|"]
    details: list[str] = []
    slices: dict[str, int] = {}
    for q in spec["queries"]:
        grades = resolve(q, colourways, families)
        relevant[q["id"]] = dict(sorted(grades.items()))
        slices[q["slice"]] = slices.get(q["slice"], 0) + 1
        n2 = sum(1 for g in grades.values() if g == 2)
        n1 = len(grades) - n2
        filters = json.dumps(q.get("filters") or {}, ensure_ascii=False)
        review.append(f"| `{q['id']}` {q['text']} | {q['slice']} | {filters if q.get('filters') else ''} | {n2} | {n1} |")
        if q.get("rule_2") and n2 == 0:
            report.problem(f"{q['id']} '{q['text']}': rule_2 matches no product")
        rng = random.Random(q["id"])
        def sample(grade: int, k: int) -> list[str]:
            pids = sorted(p for p, g in grades.items() if g == grade)
            pick = pids if len(pids) <= k else sorted(rng.sample(pids, k))
            return [f"  - {by_product[p].title} (`{by_product[p].handle}`)" for p in pick]
        details += [f"### `{q['id']}` \"{q['text']}\"", "",
                    f"- Slice: {q['slice']}" + (f"; filters: `{filters}`" if q.get("filters") else ""),
                    f"- Note: {q.get('note', '')}",
                    f"- Exact rule: `{_rule_text(q.get('rule_2'))}`",
                    f"- Close rule: `{_rule_text(q.get('rule_1'))}`",
                    f"- **{n2} exact, {n1} close.**" + (" Sample of exact:" if n2 else "")]
        details += sample(2, 12)
        if n1:
            details.append("- Sample of close:")
            details += sample(1, 8)
        details.append("")
    review += ["", "## Each query", ""] + details
    for s, n in slices.items():
        report.count(f"queries: {s}", n)
    report.count("queries", len(ids))
    if dry_run:
        return
    (folder / "relevant.json").write_text(json.dumps(
        {"generated_from": "queries.json", "catalog_sha256": config["expected"]["catalog_sha256"],
         "relevant": relevant}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (folder / "queries_review.md").write_text("\n".join(review) + "\n", encoding="utf-8")
    report.section("Files", [f"- {folder / 'relevant.json'}", f"- {folder / 'queries_review.md'}"])
