"""Connection to the local ``PRISM_Product_Search`` database (``PRISM_SEARCH_DSN``)."""

from __future__ import annotations


def connect(dsn: str):
    import psycopg

    # autocommit: every ``with conn.transaction()`` block commits on its own, so the embedding
    # cache keeps each finished chunk even if a long run is stopped
    return psycopg.connect(dsn, application_name="prism-search-index", connect_timeout=10, autocommit=True)
