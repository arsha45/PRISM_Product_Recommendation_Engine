"""``model-test``: compare embedding models on the reviewed test queries (wp4_index.md §7).

For every model × variant (with / without the description in the embedded text):
dense list (exact cosine in memory, from the embedding cache) and hybrid (dense + PostgreSQL
full-text, RRF k = 60), both collapsed to one result per product. Keyword-only is run once as
a reference. Filters (price, size) are applied inside every list. Writes only to the local
``PRISM_Product_Search`` database (``search.embedding_cache``, ``search.model_test_doc``).
"""

from __future__ import annotations

import json
import logging
import math
import statistics
import time
from pathlib import Path

import numpy as np

from src.common.csv_io import read_csv, sha256_file
from src.search_index import embedder as emb
from src.search_index.entries import Entry, build_entries
from src.search_index.eval_set import Colourway, load_colourways, resolve
from src.search_index.text import content_hash, embed_text, lexical_parts

logger = logging.getLogger(__name__)

EVAL_DIR = Path("evals/wp4_model_test")
VARIANTS = {"with": None, "without": "description"}   # variant -> field removed from the embedded text
TRGM_WHEN_FEWER_THAN = 10


# ------------------------------------------------------------------ pure helpers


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


def choose(results: dict[str, dict], speed: dict[str, float], *, margin: float = 0.02,
           max_p95_ms: float = 100.0, same_model: dict[str, str] | None = None) -> tuple[str | None, list[str]]:
    """P-1/P-2 rules. ``results``: run name ("model/variant") → overall hybrid NDCG@10.
    Per model: 'with' unless 'without' is ≥ margin better (P-2). Runs of the same underlying
    model (``same_model``) keep the higher score. Across models: fastest eligible first; a slower
    one replaces it only if ≥ margin better (P-1). Returns (run, reasons)."""
    same_model = same_model or {}
    reasons: list[str] = []
    per_model: dict[str, tuple[str, float]] = {}
    for model in sorted({r.split("/")[0] for r in results}):
        w, wo = results.get(f"{model}/with"), results.get(f"{model}/without")
        if w is not None and (wo is None or wo < w + margin):
            per_model[model] = (f"{model}/with", w)
            if wo is not None:
                reasons.append(f"{model}: keep the description (with {w:.3f}, without {wo:.3f}; P-2)")
        elif wo is not None:
            per_model[model] = (f"{model}/without", wo)
            reasons.append(f"{model}: drop the description (without {wo:.3f} ≥ with {w:.3f} + {margin}; P-2)")
    groups: dict[str, tuple[str, str, float]] = {}
    for model, (run, val) in per_model.items():
        base = same_model.get(model, model)
        if base not in groups or val > groups[base][2]:
            if base in groups:
                reasons.append(f"{model} beats {groups[base][0]} ({val:.3f} vs {groups[base][2]:.3f}): same model, higher wins")
            groups[base] = (model, run, val)
        else:
            reasons.append(f"{groups[base][0]} beats {model} ({groups[base][2]:.3f} vs {val:.3f}): same model, higher wins")
    eligible = []
    for base, (model, run, val) in groups.items():
        p95 = speed.get(model, float("inf"))
        if p95 <= max_p95_ms:
            eligible.append((p95, model, run, val))
        else:
            reasons.append(f"{model}: query p95 {p95:.0f} ms > {max_p95_ms:.0f} ms, not eligible (P-1)")
    if not eligible:
        return None, reasons + ["no eligible model"]
    eligible.sort()
    _, best_model, best_run, best_val = eligible[0]
    for p95, model, run, val in eligible[1:]:
        if val >= best_val + margin:
            reasons.append(f"{model} ({val:.3f}, p95 {p95:.0f} ms) beats faster {best_model} ({best_val:.3f}) by ≥ {margin} (P-1)")
            best_model, best_run, best_val = model, run, val
        else:
            reasons.append(f"{model} ({val:.3f}, p95 {p95:.0f} ms) does not beat faster {best_model} ({best_val:.3f}) by {margin} (P-1)")
    return best_run, reasons


# ------------------------------------------------------------------ database: keyword lists


def write_lexical_docs(conn, entries: list[Entry], lexical: dict[str, list[str]]) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS search.model_test_doc")
        cur.execute("CREATE TABLE search.model_test_doc (doc_id text PRIMARY KEY, product_id text NOT NULL, "
                    "name text NOT NULL, a text, b text, c text, lex_tsv tsvector)")
        with cur.copy("COPY search.model_test_doc (doc_id, product_id, name, a, b, c) FROM STDIN") as copy:
            for e in entries:
                parts = lexical_parts(e.fields, lexical)
                copy.write_row((e.doc_id, e.product_id, e.fields["title"], parts.get("A", ""), parts.get("B", ""),
                                parts.get("C", "")))
        cur.execute("UPDATE search.model_test_doc SET lex_tsv = "
                    "setweight(to_tsvector('english', coalesce(a, '')), 'A') || "
                    "setweight(to_tsvector('english', coalesce(b, '')), 'B') || "
                    "setweight(to_tsvector('english', coalesce(c, '')), 'C')")
        cur.execute("CREATE INDEX ON search.model_test_doc USING gin (lex_tsv)")
        cur.execute("CREATE INDEX ON search.model_test_doc USING gin (name gin_trgm_ops)")
        cur.execute("ANALYZE search.model_test_doc")


def lexical_lists(conn, text: str, allowed: list[str] | None, per_list: int,
                  table: str = "model_test_doc") -> tuple[list[str], list[str]]:
    """(full-text list, trigram name list or [] when the full-text list is long enough).
    ``table``: a table in schema ``search`` with doc_id, name and lex_tsv (the model-test scratch
    table, or an index version table)."""
    import re
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", table):
        raise ValueError(f"bad table name {table!r}")
    with conn.cursor() as cur:
        cur.execute(f"""SELECT doc_id FROM search.{table}, websearch_to_tsquery('english', %(q)s) tsq
                       WHERE lex_tsv @@ tsq AND (%(ids)s::text[] IS NULL OR doc_id = ANY(%(ids)s))
                       ORDER BY ts_rank_cd(lex_tsv, tsq) DESC, doc_id LIMIT %(n)s""",
                    {"q": text, "ids": allowed, "n": per_list * 3})
        fts = [r[0] for r in cur.fetchall()]
        trgm: list[str] = []
        if len(fts) < TRGM_WHEN_FEWER_THAN:
            cur.execute(f"""SELECT doc_id FROM search.{table}
                           WHERE %(q)s <%% name AND (%(ids)s::text[] IS NULL OR doc_id = ANY(%(ids)s))
                           ORDER BY word_similarity(%(q)s, name) DESC, doc_id LIMIT %(n)s""",
                        {"q": text, "ids": allowed, "n": per_list * 3})
            trgm = [r[0] for r in cur.fetchall()]
    return fts, trgm


# ------------------------------------------------------------------ the run


def _passes(filters: dict, e: Entry) -> bool:
    cw = Colourway(e.product_id, e.handle, e.fields["title"], e.colour_name, e.fields, set(e.sizes),
                   list(e.prices.values()))
    from src.search_index.eval_set import passes_filters
    return passes_filters(filters, cw)


def _rss_reset() -> None:
    try:
        Path("/proc/self/clear_refs").write_text("5")
    except OSError:
        pass


def _rss_peak_gb() -> float:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) / 1024 / 1024
    except OSError:
        pass
    return float("nan")


PARTS_DIR = Path("reports/model_test_parts")


def _be_gentle() -> None:
    """Lowest CPU and disk priority, so the desktop stays responsive."""
    import os
    import subprocess
    try:
        os.nice(19)
    except OSError:
        pass
    subprocess.run(["ionice", "-c3", "-p", str(os.getpid())], capture_output=True)


def _prepare(config: dict, conn, report, queries: list[dict], families: dict) -> dict | None:
    """Inputs checked, entries built, keyword lists computed (identical for every model)."""
    et, rv = config["entry_text"], config["retrieval"]
    per_list, k_rrf, max_cw = rv["per_list"], rv["rrf_k"], rv["max_colourways_per_product"]
    catalog_sha = sha256_file(config["catalog"])
    report.set("catalog.csv SHA-256", f"`{catalog_sha}`")
    if not report.check("catalog.csv SHA-256", catalog_sha == config["expected"]["catalog_sha256"], catalog_sha[:16]):
        return None
    relevant_file = json.loads((EVAL_DIR / "relevant.json").read_text(encoding="utf-8"))["relevant"]
    colourways = load_colourways(config["catalog"])
    fresh = {q["id"]: resolve(q, colourways, families) for q in queries}
    same = all(fresh[q["id"]] == relevant_file.get(q["id"], {}) for q in queries)
    if not report.check("relevant.json up to date", same, "matches the reviewed rules" if same else
                        "re-run resolve-queries"):
        return None
    entries = build_entries(read_csv(config["catalog"]).to_dict("records"))
    doc_product = {e.doc_id: e.product_id for e in entries}
    report.check("entries", len(entries) == config["expected"]["colourways"], f"{len(entries)} product + colour entries")
    write_lexical_docs(conn, entries, et["lexical"])
    allowed: dict[str, list[str] | None] = {}
    lex: dict[str, tuple[list[str], list[str]]] = {}
    lex_ms: list[float] = []
    for q in queries:
        f = q.get("filters") or {}
        allowed[q["id"]] = [e.doc_id for e in entries if _passes(f, e)] if f else None
        t0 = time.monotonic()
        fts, trgm = lexical_lists(conn, q["text"], allowed[q["id"]], per_list)
        lex_ms.append((time.monotonic() - t0) * 1000)
        lex[q["id"]] = (cap_per_product(fts, doc_product, max_cw)[:per_list],
                        cap_per_product(trgm, doc_product, max_cw)[:per_list])
    return {"entries": entries, "doc_product": doc_product, "fresh": fresh, "allowed": allowed, "lex": lex,
            "lex_ms": lex_ms, "per_list": per_list, "k_rrf": k_rrf, "max_cw": max_cw,
            "titles": {e.product_id: e.fields["title"] for e in entries}}


def _keyword_only(ctx: dict, queries: list[dict]) -> tuple[dict, dict]:
    results, rankings = {}, {}
    for q in queries:
        lists = [lst for lst in ctx["lex"][q["id"]] if lst]
        ranked = collapse([d for d, _ in rrf(lists, ctx["k_rrf"])], ctx["doc_product"])
        rankings[q["id"]] = ranked[:10]
        if q.get("rule_2"):
            results[q["id"]] = score(ranked, ctx["fresh"][q["id"]])
    return {"lexical": results}, {"lexical": rankings}


def run_part(config: dict, conn, report, model: str, variants: list[str], queries: list[dict],
             families: dict) -> None:
    """One model, in its own process: embed (cache), score, time queries, write its part file."""
    _be_gentle()
    ctx = _prepare(config, conn, report, queries, families)
    if ctx is None:
        return
    et, rt = config["entry_text"], config["runtime"]
    entries, doc_product, lex = ctx["entries"], ctx["doc_product"], ctx["lex"]
    guard = {k: rt[k] for k in ("min_free_gb", "low_memory_wait_s", "low_memory_retries")}
    emb.wait_for_memory(**{"min_free_gb": rt["min_free_gb"], "wait_s": rt["low_memory_wait_s"],
                           "retries": rt["low_memory_retries"]})
    _rss_reset()
    embedder = emb.Embedder(model, config["models"][model], threads=rt["threads"])
    perf = {"load_s": round(embedder.load_seconds, 1), "embedded": 0, "embed_s": 0.0,
            "threads": rt["threads"], "batch_size": rt["batch_size"]}
    results: dict[str, dict] = {}
    rankings: dict[str, dict] = {}
    for variant in variants:
        fields = [f for f in et["embed_fields"] if f != VARIANTS[variant]]
        texts = [embed_text(e.fields, fields) for e in entries]
        hashes = [content_hash(et["template_version"], model, t) for t in texts]
        logger.info("%s/%s: %d entries", model, variant, len(entries))
        matrix, new, secs = emb.embed_with_cache(conn, embedder, hashes, texts, [e.fields["title"] for e in entries],
                                                 chunk=rt["chunk"], batch_size=rt["batch_size"], guard=guard)
        perf["embedded"] += new
        perf["embed_s"] += secs
        run_name = f"{model}/{variant}"
        results[run_name] = {"dense": {}, "hybrid": {}}
        rankings[run_name] = {"dense": {}, "hybrid": {}}
        for q in queries:
            sims = matrix @ embedder.embed_query(q["text"])
            docs = [entries[i].doc_id for i in np.argsort(-sims)]
            ids = ctx["allowed"][q["id"]]
            if ids is not None:
                ok = set(ids)
                docs = [d for d in docs if d in ok]
            dense = cap_per_product(docs, doc_product, ctx["max_cw"])[:ctx["per_list"]]
            dense_rank = collapse(dense, doc_product)
            hybrid_rank = collapse([d for d, _ in rrf([dense] + [lst for lst in lex[q["id"]] if lst], ctx["k_rrf"])],
                                   doc_product)
            rankings[run_name]["dense"][q["id"]] = dense_rank[:10]
            rankings[run_name]["hybrid"][q["id"]] = hybrid_rank[:10]
            if q.get("rule_2"):
                results[run_name]["dense"][q["id"]] = score(dense_rank, ctx["fresh"][q["id"]])
                results[run_name]["hybrid"][q["id"]] = score(hybrid_rank, ctx["fresh"][q["id"]])
    for q in queries[:3]:                      # warm-up
        embedder.embed_query(q["text"])
    times = []
    for _ in range(3):
        for q in queries:
            t0 = time.perf_counter()
            embedder.embed_query(q["text"])
            times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    perf.update({"p50_ms": round(statistics.median(times), 1), "p95_ms": round(times[int(0.95 * (len(times) - 1))], 1),
                 "peak_rss_gb": round(_rss_peak_gb(), 2)})
    logger.info("%s: query p50 %.0f ms, p95 %.0f ms, peak RAM %.1f GB (%d threads)", model, perf["p50_ms"],
                perf["p95_ms"], perf["peak_rss_gb"], rt["threads"])
    kw_results, kw_rankings = _keyword_only(ctx, queries)
    PARTS_DIR.mkdir(parents=True, exist_ok=True)
    (PARTS_DIR / f"{model}.json").write_text(json.dumps(
        {"model": model, "variants": variants, "results": results, "rankings": rankings, "perf": perf,
         "keyword_only": {"results": kw_results, "rankings": kw_rankings}, "lex_ms": ctx["lex_ms"],
         "lex_counts": {"full-text list empty (queries)": sum(1 for q in queries if not lex[q["id"]][0]),
                        "trigram list used (queries)": sum(1 for q in queries if lex[q["id"]][1])},
         "catalog_sha256": config["expected"]["catalog_sha256"]}, indent=1), encoding="utf-8")
    report.count("entries embedded now", perf["embedded"])
    report.section("Part file", [f"`{PARTS_DIR / (model + '.json')}`"])


def run(config: dict, conn, report, *, models: list[str] | None = None, variants: list[str] | None = None,
        timestamp: str = "", part: bool = False, merge_only: bool = False) -> None:
    """Parent: run each model in its own process, one after another, then merge the parts.
    With ``part``: the child for one model. With ``merge_only``: just merge existing parts."""
    import subprocess
    import sys

    spec = json.loads((EVAL_DIR / "queries.json").read_text(encoding="utf-8"))
    queries, families = spec["queries"], spec["colour_families"]
    models = models or list(config["models"])
    variants = variants or list(VARIANTS)
    if part:
        if len(models) != 1:
            raise SystemExit("--part runs exactly one model")
        report.step = "model-test-part"
        report.set("Model", models[0])
        run_part(config, conn, report, models[0], variants, queries, families)
        return

    report.set("Models", ", ".join(models))
    report.set("Variants", ", ".join(variants))
    if not merge_only:
        for model in models:
            logger.info("=== %s: separate process ===", model)
            cmd = [sys.executable, "-m", "src.search_index.run", "model-test", "--part", "--models", model,
                   "--variants", ",".join(variants)]
            rc = subprocess.run(cmd).returncode
            if rc != 0:
                report.problem(f"{model}: process exited with {rc}; stopped (see its model-test-part report). "
                               "Finished chunks are cached: re-run to resume.")
                return
    _merge(config, report, models, queries, timestamp)


def _merge(config: dict, report, models: list[str], queries: list[dict], timestamp: str) -> None:
    results: dict[str, dict] = {}
    rankings: dict[str, dict] = {}
    perf: dict[str, dict] = {}
    lex_ms: list[float] = []
    for model in models:
        path = PARTS_DIR / f"{model}.json"
        if not path.exists():
            report.problem(f"{model}: no part file {path}")
            continue
        part = json.loads(path.read_text(encoding="utf-8"))
        if part["catalog_sha256"] != config["expected"]["catalog_sha256"]:
            report.problem(f"{model}: part file is from another catalogue")
            continue
        results.update(part["results"])
        rankings.update(part["rankings"])
        perf[model] = part["perf"]
        results["keyword-only"] = part["keyword_only"]["results"]
        rankings["keyword-only"] = part["keyword_only"]["rankings"]
        lex_ms = part["lex_ms"]
        for k, v in part.get("lex_counts", {}).items():
            report.count(k, v)
    if not perf:
        return
    results = {"keyword-only": results.pop("keyword-only"), **results}
    rv = config["retrieval"]
    report.set("Retrieval", f"per list {rv['per_list']}, RRF k {rv['rrf_k']}, ≤ {rv['max_colourways_per_product']} "
                            f"colours per product per list, full-text websearch_to_tsquery('english'), trigram name "
                            f"list when full-text < {TRGM_WHEN_FEWER_THAN}")
    report.set("Queries", f"{len(queries)} ({sum(1 for q in queries if q.get('rule_2'))} scored)")
    from src.common.csv_io import read_csv as _read
    titles = dict(zip(*[_read(config["catalog"])[c] for c in ("product_id", "title")]))
    scored = [q for q in queries if q.get("rule_2")]
    raw_path = Path("reports") / f"wp4_model_test_{timestamp}.json"
    raw_path.write_text(json.dumps({"results": results, "perf": perf, "rankings": rankings}, indent=1),
                        encoding="utf-8")
    _write_report(report, queries, scored, results, rankings, perf, titles, lex_ms, config, raw_path)


# ------------------------------------------------------------------ report


def _mean(d: dict[str, dict], metric: str, ids: list[str]) -> float:
    vals = [d[i][metric] for i in ids if i in d]
    return sum(vals) / len(vals) if vals else float("nan")


def _write_report(report, queries, scored, results, rankings, perf, titles, lex_ms, config, raw_path) -> None:
    ids = [q["id"] for q in scored]
    slices = list(dict.fromkeys(q["slice"] for q in scored))
    rows = []
    for run_name, modes in results.items():
        for mode, d in modes.items():
            rows.append([run_name, mode] + [f"{_mean(d, m, ids):.3f}" for m in ("ndcg10", "recall50", "mrr10")])
    report.table("Overall (scored queries)", ["Run", "Mode", "NDCG@10", "Recall@50 (capped)", "MRR@10"], rows)

    rows = []
    for run_name, modes in results.items():
        mode = "lexical" if run_name == "keyword-only" else "hybrid"
        d = modes[mode]
        rows.append([f"{run_name} ({mode})"] + [
            f"{_mean(d, 'ndcg10', [q['id'] for q in scored if q['slice'] == s]):.3f}" for s in slices])
    report.table("NDCG@10 by slice", ["Run"] + slices, rows)

    rows = [[m, p["load_s"], p["embedded"], f"{p['embedded'] / p['embed_s']:.1f}" if p["embed_s"] else "cached",
             round(p["embed_s"] / 60, 1), p.get("p50_ms", ""), p.get("p95_ms", ""), p.get("peak_rss_gb", "")]
            for m, p in perf.items()]
    lex_ms_sorted = sorted(lex_ms)
    report.table("Speed and memory on this machine (CPU)",
                 ["Model", "Load (s)", "Entries embedded now", "Entries/s", "Embedding (min)",
                  "Query embed p50 (ms)", "Query embed p95 (ms)", "Peak RAM (GB)"], rows)
    report.section("Keyword query time", [f"Full-text + trigram SQL per query: p50 "
                                          f"{statistics.median(lex_ms_sorted):.0f} ms, max {lex_ms_sorted[-1]:.0f} ms."])

    hybrid = {r: _mean(m["hybrid"], "ndcg10", ids) for r, m in results.items() if "hybrid" in m}
    speed = {m: p.get("p95_ms", float("inf")) for m, p in perf.items()}
    same_model = {m: config["models"][m]["hf_id"] for m in perf}
    best, reasons = choose(hybrid, speed, same_model=same_model)
    report.section("Recommendation (P-1, P-2)", [f"**{best or 'none'}**", ""] + [f"- {r}" for r in reasons]
                   + ["", "The user picks the model; the choice goes into config.json `model`."])
    report.set("Recommended", best or "none")

    run_names = [r for r in results if r != "keyword-only"]
    rows = []
    for q in scored:
        rows.append([f"`{q['id']}` {q['text']}"] + [f"{results[r]['hybrid'].get(q['id'], {}).get('ndcg10', float('nan')):.2f}"
                                                     for r in run_names]
                    + [f"{results['keyword-only']['lexical'][q['id']]['ndcg10']:.2f}"])
    report.table("Hybrid NDCG@10 per query", ["Query"] + run_names + ["keyword-only"], rows)

    lines = []
    for q in queries:
        if q.get("rule_2"):
            continue
        lines.append(f"- `{q['id']}` \"{q['text']}\":")
        for r in run_names:
            top = rankings[r]["hybrid"][q["id"]][:3]
            lines.append(f"  - {r}: " + "; ".join(titles[p] for p in top))
    report.section("No-match queries: top 3 (hybrid), not scored", lines)
    report.section("Raw results", [f"Top-10 rankings and per-query metrics: `{raw_path}`"])
