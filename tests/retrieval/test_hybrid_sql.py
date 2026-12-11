"""retrieval/hybrid_sql.py: statement shapes and the relation check."""

import pytest

from src.retrieval.hybrid_sql import search_sql


def test_search_sql_shapes_and_relation_check():
    hnsw = search_sql("search.colourway_doc_live", ["in_stock"], exact=False, mode="hybrid")
    assert "dense_raw AS MATERIALIZED" in hnsw and "ORDER BY embedding <=> %(q)s::vector LIMIT %(raw)s" in hnsw
    assert "websearch_to_tsquery('english', %(t)s)" in hnsw and "<%% name" in hnsw
    assert "(SELECT count(*) FROM lex) < %(trgm_below)s" in hnsw
    exact = search_sql("search.colourway_doc_v2", [], exact=True, mode="hybrid")
    assert "embedding <=> %(q)s::vector AS dist FROM search.colourway_doc_v2 WHERE true)" in exact   # no ORDER BY: exact
    assert "ORDER BY embedding" not in exact and " f " not in exact          # lists read the table, not a CTE copy
    assert "FROM search.colourway_doc_v2, websearch_to_tsquery" in hnsw.replace("colourway_doc_live", "colourway_doc_v2")
    lexical = search_sql("search.colourway_doc_v2", [], exact=True, mode="lexical")
    assert "%(q)s" not in lexical and "FROM dense" not in lexical
    dense = search_sql("search.colourway_doc_v2", [], exact=False, mode="dense")
    assert "FROM lex" not in dense
    with pytest.raises(ValueError):
        search_sql("public.users", [], exact=True, mode="hybrid")
