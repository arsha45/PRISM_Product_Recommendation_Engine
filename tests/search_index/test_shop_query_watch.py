"""Pure parts of shop-sync, query, the §9 shop comparison and watch (wp4_index.md §6.3, §6.4, §8, §9)."""

import json
from datetime import datetime

import pytest

from src.search_index import query as q
from src.search_index import watch
from src.search_index.build import assemble, saleor_index
from src.search_index.entries import build_entries
from src.search_index.index_checks import compare_to_shop
from src.search_index.shop import description_text, shop_state, unknown_values
from src.search_index.shop_sync import price_mismatches

ATTRS = ["material", "fit"]
CONFIG = {
    "saleor": {"thumbnail_size": 512},
    "entry_text": {"template_version": 1, "embed_fields": ["title", "color", "tags"],
                   "lexical": {"A": ["title"], "B": ["color"], "C": []}, "filter_columns": ["color", "material"]},
}


def _row(sku, color, size, price=900, pid="p1"):
    return {"product_id": pid, "handle": f"h-{pid}", "sku": sku, "title": f"Top {pid}", "color": color, "size": size,
            "price_inr": str(price), "material": "Cotton", "tags": "casual"}


def _variant(sku, colour, size, price, vid=None):
    return {"id": vid or f"V{sku}", "sku": sku, "media": [], "pricing": {"price": {"gross": {"amount": price}}},
            "attributes": [{"attribute": {"slug": "w-colour"}, "values": [{"name": colour}]},
                           {"attribute": {"slug": "w-size"}, "values": [{"name": size}]}]}


def _product(pid, ext, variants, name="Top", **extra):
    return {"id": pid, "name": name, "slug": f"s-{pid}", "externalReference": ext, "media": [], "variants": variants,
            "created": "2026-12-20T00:00:00+00:00", **extra}


def _catalog():
    rows = [_row("1", "Black", "S"), _row("2", "Black", "M"), _row("3", "White", "S"), _row("9", "Red", "S", pid="p9")]
    return build_entries(rows), {r["sku"]: r["size"].lower() for r in rows}


# ------------------------------------------------------------------ shop state (D-6, P-9)


def test_description_text_from_editorjs_and_html():
    raw = json.dumps({"blocks": [{"data": {"text": "Soft <b>woven</b> &amp; light."}},
                                 {"data": {"items": ["Machine wash", {"content": "Dry flat"}]}}]})
    assert description_text(raw) == "Soft woven & light. Machine wash Dry flat"
    assert description_text("<p>plain</p>") == "plain"
    assert description_text(None) == ""


def test_shop_state_trims_archived_and_adds_new_sizes_colours_products():
    catalog, sku_size = _catalog()
    products = [
        _product("P1", "p1", [_variant("1", "Black", "S", 999), _variant("3", "White", "S", 899),
                              _variant("4", "BLACK", "L", 1099),        # new size of a known colour
                              _variant("5", "Green", "S", 950)]),       # new colour of a catalogue product
        # p9 (Red) archived: not in the listing
        _product("P2", "odoo-tmpl-77", [_variant("6", "Blue", "M", 1500), _variant("7", "Blue", "L", 1600),
                                        {"id": "V8", "sku": "8", "attributes": [], "pricing": None}],
                 name="Blue Floral Maxi", category={"name": "Dresses"},
                 description=json.dumps({"blocks": [{"data": {"text": "Floaty."}}]}),
                 attributes=[{"attribute": {"slug": "w-material"}, "values": [{"name": "Chiffon"}]}]),
    ]
    st = shop_state(catalog, sku_size, products, ATTRS)
    by = {e.doc_id: e for e in st.entries}
    assert set(by) == {"p1--black", "p1--white", "p1--green", "odoo-tmpl-77--blue"}
    assert [e.doc_id for e in st.archived] == ["p9--red"] and st.removed_skus == ["2", "9"]
    assert by["p1--black"].codes == ["1", "4"]                               # SKU 2 is not in the listing
    assert by["p1--black"].sizes == ["s", "l"] and by["p1--black"].source == "catalog"
    green = by["p1--green"]
    assert green.source == "shop" and green.fields["tags"] == "casual" and green.fields["color"] == "Green"
    new = by["odoo-tmpl-77--blue"]
    assert new.source == "shop" and new.fields["title"] == "Blue Floral Maxi" and new.fields["product_type"] == ""
    assert new.fields["category"] == "Dresses" and new.fields["material"] == "Chiffon"
    assert new.fields["description"] == "Floaty." and new.sizes == ["m", "l"] and new.prices == {"m": 1500, "l": 1600}
    assert by["p1--black"].colour_count == 3 and new.colour_count == 1
    assert st.skipped == ["8"] and sorted(st.added_skus) == ["4", "5", "6", "7"]
    assert st.sku_size["4"] == "l" and "9" not in st.sku_size
    assert catalog[0].codes == ["1", "2"]                                    # input not mutated
    values = {"color": {"black", "white", "green"}, "material": {"cotton"}, "size": {"s", "m"}}
    assert sorted(unknown_values(st.entries, values, ["color", "material"])) == [
        ("odoo-tmpl-77--blue", "color", "blue"), ("odoo-tmpl-77--blue", "material", "chiffon"),
        ("odoo-tmpl-77--blue", "size", "l")]


# ------------------------------------------------------------------ comparison with the live table (§6.3, §9)


def _docs():
    catalog, sku_size = _catalog()
    products = [_product("P1", "p1", [_variant("1", "Black", "S", 999), _variant("2", "Black", "M", 1099),
                                      _variant("3", "White", "S", 899)]),
                _product("P9", "p9", [_variant("9", "Red", "S", 900)])]
    st = shop_state(catalog, sku_size, products, ATTRS)
    variants, media = saleor_index(products)
    return {d.entry.doc_id: d for d in assemble(st.entries, st.sku_size, variants, media, {}, CONFIG, "m")}, variants, st


def _row_of(d):
    return {"content_hash": d.hash, "variant_prices": dict(d.variant_prices), "codes": list(d.entry.codes),
            "sizes": list(d.entry.sizes), "image_path": d.image_path, "saleor_product_id": d.saleor_product_id,
            "saleor_slug": d.saleor_slug, "colour_count": d.entry.colour_count, "source": d.entry.source,
            "colour_name": d.entry.colour_name, "attrs": dict(d.attrs), "variant_ids": dict(d.variant_ids),
            "name": d.name}


def test_compare_to_shop_kinds():
    docs, _, _ = _docs()
    rows = {k: _row_of(d) for k, d in docs.items()}
    assert not any(compare_to_shop(rows, docs).values())
    rows["p1--black"]["content_hash"] = "old"                         # renamed → re-embed
    rows["p1--white"]["variant_prices"] = {"s": 799}                  # price only
    rows["p1--white"]["codes"] = ["3", "x"]                           # sizes/SKUs
    rows["gone--x"] = dict(rows["p9--red"])                           # archived
    del rows["p9--red"]                                               # new
    diff = compare_to_shop(rows, docs)
    assert diff["text"] == ["p1--black"] and diff["price"] == ["p1--white"] and diff["sizes"] == ["p1--white"]
    assert diff["missing"] == ["p9--red"] and diff["extra"] == ["gone--x"] and not diff["image"]
    rows2 = {k: _row_of(d) for k, d in docs.items()}
    rows2["p1--black"]["codes"] = list(reversed(rows2["p1--black"]["codes"]))   # order alone is not a change
    rows2["p1--white"]["colour_count"] = 5
    diff2 = compare_to_shop(rows2, docs)
    assert not diff2["sizes"] and diff2["other"] == ["p1--white"]


def test_price_mismatches_lists_only_differences():
    docs, variants, st = _docs()
    odoo = {"1": 999.0, "2": 1000.0, "3": 899.004}
    assert price_mismatches(docs.values(), variants, st.sku_size, odoo) == [("2", "Top", "m", 1099.0, 1000.0)]


# ------------------------------------------------------------------ query filters and SQL (§8)

SCHEMA = {"color": {"type": "enum", "rules": {"values": ["black", "red"]}},
          "size": {"type": "enum", "rules": {"values": ["m", "xl"]}},
          "best_for": {"type": "string"},
          "price_inr": {"type": "number_range", "rules": {"operators": ["$eq", "$lt", "$gt", "$gte", "$lte"]}},
          "rating": {"type": "number_range", "rules": {"operators": ["$gte"]}}}


def test_clean_filters_validates_and_warns():
    clean, warns = q.clean_filters({"color": ["Black", "teal"], "sizes": "XL", "price_inr": {"$lte": 3000, "$x": 1},
                                    "rating": {"$lte": 4}, "best_for": "work", "brand": "x"}, SCHEMA, ["color"])
    assert clean == {"color": ["black"], "size": ["xl"], "price_inr": {"$lte": 3000.0}}
    joined = " ".join(warns)
    for bit in ("'teal'", "'$x'", "rating: unknown operator '$lte'", "'best_for'", "'brand'"):
        assert bit in joined
    assert q.clean_filters({"price_inr": 3000}, SCHEMA, [])[0] == {}
    assert q.clean_filters({"price_inr": {"$lte": "3000"}}, SCHEMA, [])[0] == {}


def test_filter_sql_uses_parameters_only():
    conds, params = q.filter_sql({"color": ["black"], "size": ["m"], "price_inr": {"$gte": 1000.0, "$lte": 3000.0}},
                                 include_out_of_stock=False)
    assert conds[0] == "in_stock"
    assert "(attrs ->> %(c0)s) = ANY(%(f0)s::text[])" in conds and params["c0"] == "color"
    assert "price_inr >= %(f1_0)s" in conds and "price_inr <= %(f1_1)s" in conds
    assert "sizes_in_stock && %(f2)s::text[]" in conds
    conds2, _ = q.filter_sql({"size": ["m"]}, include_out_of_stock=True)
    assert conds2 == ["sizes && %(f0)s::text[]"]
    for v in params.values():
        assert v in ("color", ["black"], ["m"], 1000.0, 3000.0)


def test_search_sql_shapes_and_relation_check():
    hnsw = q.search_sql("search.colourway_doc_live", ["in_stock"], exact=False, mode="hybrid")
    assert "dense_raw AS MATERIALIZED" in hnsw and "ORDER BY embedding <=> %(q)s::vector LIMIT %(raw)s" in hnsw
    assert "websearch_to_tsquery('english', %(t)s)" in hnsw and "<%% name" in hnsw
    assert "(SELECT count(*) FROM lex) < %(trgm_below)s" in hnsw
    exact = q.search_sql("search.colourway_doc_v2", [], exact=True, mode="hybrid")
    assert "embedding <=> %(q)s::vector AS dist FROM search.colourway_doc_v2 WHERE true)" in exact   # no ORDER BY: exact
    assert "ORDER BY embedding" not in exact and " f " not in exact          # lists read the table, not a CTE copy
    assert "FROM search.colourway_doc_v2, websearch_to_tsquery" in hnsw.replace("colourway_doc_live", "colourway_doc_v2")
    lexical = q.search_sql("search.colourway_doc_v2", [], exact=True, mode="lexical")
    assert "%(q)s" not in lexical and "FROM dense" not in lexical
    dense = q.search_sql("search.colourway_doc_v2", [], exact=False, mode="dense")
    assert "FROM lex" not in dense
    with pytest.raises(ValueError):
        q.search_sql("public.users", [], exact=True, mode="hybrid")


def test_collapse_and_format():
    rows = [dict(zip(q.CARD_COLUMNS, r)) for r in [
        ("a--black", "a", "Midi Dress", "Black", 2599, ["s", "m"], 3, "s", "/i", True, 1, 2, None, 0.033),
        ("b--red", "b", "Wrap Dress", "Red", 1999, [], 1, "s", "/i", False, 2, None, None, 0.016),
        ("a--white", "a", "Midi Dress", "White", 2599, ["l"], 3, "s", "/i", True, 3, 1, None, 0.032)]]
    cards = q.collapse(rows)
    assert [c["product_id"] for c in cards] == ["a", "b"] and cards[0]["matched_colours"] == ["Black", "White"]
    lines = q.format_cards("midi dress", q.Result(rows, 5900, "hnsw", 12.0, 70.0), cards, "hybrid")
    assert "hnsw scan" in lines[0] and "embed 70 ms" in lines[0]
    assert "Black +1" in lines[2] and "out of stock" in lines[3]
    assert q.format_cards("x", q.Result([], 0, "-", 1.0), [], "lexical")[1].strip() == "no results"
    assert q.SKU.fullmatch("100100477831242") and not q.SKU.fullmatch("10010047783124")


# ------------------------------------------------------------------ watch (§6.4)


def test_stock_interval_from_env_or_config():
    cfg = {"schedule": {"stock_every_minutes": 30}}
    assert watch.stock_every_minutes(cfg, {}) == 30
    assert watch.stock_every_minutes(cfg, {"SEARCH_STOCK_EVERY_MINUTES": "45"}) == 45
    for bad in ("0", "-5", "ten"):
        with pytest.raises(SystemExit):
            watch.stock_every_minutes(cfg, {"SEARCH_STOCK_EVERY_MINUTES": bad})


def test_next_daily():
    assert watch.next_daily(datetime(2026, 12, 11, 1, 0), "02:00") == datetime(2026, 12, 11, 2, 0)
    assert watch.next_daily(datetime(2026, 12, 11, 2, 0), "02:00") == datetime(2026, 12, 12, 2, 0)
    assert watch.next_daily(datetime(2026, 12, 11, 23, 30), "02:00") == datetime(2026, 12, 12, 2, 0)


def test_watch_loop_runs_on_schedule_and_survives_failures(monkeypatch):
    clock = {"t": datetime(2026, 12, 11, 1, 0)}
    calls = []
    results = iter([(False, False), (True, True), (True, False), (True, False)])
    monkeypatch.setattr(watch, "stock_once", lambda cfg: calls.append(("stock", clock["t"])) or next(results))
    monkeypatch.setattr(watch, "shop_sync_once", lambda: calls.append(("shop", clock["t"])) or True)
    monkeypatch.delenv("SEARCH_STOCK_EVERY_MINUTES", raising=False)

    def sleep(seconds):
        from datetime import timedelta
        clock["t"] += timedelta(seconds=seconds)
        if clock["t"] >= datetime(2026, 12, 11, 2, 31):
            raise KeyboardInterrupt

    class Rep:
        def __init__(self):
            self.counts, self.header = {}, {}
        def count(self, k, v): self.counts[k] = v          # noqa: E301,E704
        def set(self, k, v): self.header[k] = v            # noqa: E301,E704

    rep = Rep()
    cfg = {"schedule": {"stock_every_minutes": 30, "shop_sync": "nightly", "shop_sync_at": "02:00"}}
    watch.run(cfg, rep, sleep=sleep, now=lambda: clock["t"])
    assert [c[0] for c in calls] == ["stock", "stock", "stock", "shop", "stock"]   # both due at 02:00: stock first
    assert [c[1].strftime("%H:%M") for c in calls] == ["01:00", "01:30", "02:00", "02:00", "02:30"]
    assert rep.counts == {"stock runs": 4, "stock runs failed": 1, "stock runs with changes (report written)": 1,
                          "shop-sync runs": 1, "shop-sync runs failed": 0}
    for bad in ("hourly", 0, True):
        with pytest.raises(SystemExit):
            watch.run({"schedule": {"stock_every_minutes": 30, "shop_sync": bad, "shop_sync_at": "02:00"}}, rep)


def test_shop_sync_every_n_minutes_and_off():
    t = datetime(2026, 12, 11, 10, 0)
    assert watch.first_shop_sync({"shop_sync": 60, "shop_sync_at": "02:00"}, t) == datetime(2026, 12, 11, 11, 0)
    assert watch.next_shop_sync({"shop_sync": 60, "shop_sync_at": "02:00"}, t) == datetime(2026, 12, 11, 11, 0)
    assert watch.first_shop_sync({"shop_sync": "off", "shop_sync_at": "02:00"}, t) is None
    assert watch.first_shop_sync({"shop_sync": "nightly", "shop_sync_at": "02:00"}, t) == datetime(2026, 12, 12, 2, 0)
