"""Saleor GraphQL client: retry with exponential backoff, multipart upload, pagination.

Retries (``attempts``, default 4; waits backoff, 2×backoff, 4×backoff…):
- queries: on connection errors, timeouts, HTTP 429 and 5xx;
- mutations: only when the request was certainly not applied (connect timeout/refused,
  HTTP 429, 503). A read timeout, a dropped connection or 500/502/504 after a mutation
  was sent raises :class:`SaleorAmbiguous`, so the caller re-reads before trying again
  (every step is idempotent, so a re-run also repairs it).

Logs the operation name, timing and attempts at DEBUG; never the token or payloads.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Iterator
from typing import Any

import requests

logger = logging.getLogger(__name__)

_OP = re.compile(r"\b(query|mutation)\s+(\w+)")
_SAFE_STATUS = {429, 503}
_RETRY_STATUS = {429, 500, 502, 503, 504}


class SaleorError(Exception):
    """GraphQL ``errors`` or an HTTP failure that retries did not cure."""


class SaleorAmbiguous(SaleorError):
    """A mutation may or may not have been applied."""


class SaleorMutationError(SaleorError):
    def __init__(self, root: str, errors: list[dict]):
        self.root, self.errors = root, errors
        super().__init__(f"{root}: " + "; ".join(
            f"{e.get('field') or e.get('path') or ''} {e.get('code') or ''} {e.get('message') or ''}".strip()
            for e in errors))


class SaleorClient:
    def __init__(self, url: str, token: str, *, timeout: float = 120, attempts: int = 4,
                 backoff: float = 2.0, session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.url, self.timeout, self.attempts, self.backoff = url, timeout, attempts, backoff
        self.session = session or requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"
        self.sleep = sleep

    def clone(self) -> "SaleorClient":
        """A client with its own HTTP session (one per thread)."""
        c = SaleorClient(self.url, "", timeout=self.timeout, attempts=self.attempts, backoff=self.backoff,
                         sleep=self.sleep)
        c.session.headers["Authorization"] = self.session.headers["Authorization"]
        return c

    # -------------------------------------------------------------- core
    def execute(self, query: str, variables: dict | None = None, *,
                files: dict[str, tuple[str, bytes, str]] | None = None) -> dict[str, Any]:
        m = _OP.search(query)
        kind, name = (m.group(1), m.group(2)) if m else ("query", "anonymous")
        is_mutation = kind == "mutation"
        body = {"query": query, "variables": variables or {}}
        for attempt in range(1, self.attempts + 1):
            started = time.monotonic()
            try:
                if files:
                    resp = self.session.post(self.url, timeout=self.timeout, data={
                        "operations": json.dumps(body),
                        "map": json.dumps({key: [f"variables.{key}"] for key in files}),
                    }, files=files)
                else:
                    resp = self.session.post(self.url, json=body, timeout=self.timeout)
            except requests.ConnectTimeout as exc:
                self._retry_or_raise(name, attempt, f"connect timeout: {exc}", SaleorError)
                continue
            except (requests.Timeout, requests.ConnectionError) as exc:
                if is_mutation and not _never_sent(exc):
                    raise SaleorAmbiguous(f"{name}: {type(exc).__name__} after sending") from exc
                self._retry_or_raise(name, attempt, f"{type(exc).__name__}: {exc}", SaleorError)
                continue
            ms = int((time.monotonic() - started) * 1000)
            if resp.status_code in _RETRY_STATUS:
                if is_mutation and resp.status_code not in _SAFE_STATUS:
                    raise SaleorAmbiguous(f"{name}: HTTP {resp.status_code} after sending")
                self._retry_or_raise(name, attempt, f"HTTP {resp.status_code}", SaleorError)
                continue
            try:
                payload = resp.json()
            except ValueError:
                raise SaleorError(f"{name}: HTTP {resp.status_code}, not JSON: {resp.text[:200]}")
            logger.debug("saleor %s %s %d ms (attempt %d)", kind, name, ms, attempt)
            if payload.get("errors"):
                raise SaleorError(f"{name}: " + "; ".join(e.get("message", str(e)) for e in payload["errors"]))
            return payload["data"]
        raise AssertionError("unreachable")

    def _retry_or_raise(self, name: str, attempt: int, why: str, exc_type: type[Exception]) -> None:
        if attempt >= self.attempts:
            raise exc_type(f"{name}: {why} (gave up after {attempt} attempts)")
        wait = self.backoff * 2 ** (attempt - 1)
        logger.debug("saleor %s: %s; retry %d in %.1fs", name, why, attempt, wait)
        self.sleep(wait)

    # -------------------------------------------------------------- helpers
    def mutate(self, query: str, variables: dict, root: str) -> dict[str, Any]:
        """Run a mutation; return data[root]; raise SaleorMutationError on its ``errors``."""
        result = self.execute(query, variables)[root]
        if result.get("errors"):
            raise SaleorMutationError(root, result["errors"])
        return result

    def paginate(self, query: str, variables: dict, path: list[str], page: int = 100) -> Iterator[dict]:
        """Nodes of a connection; the query takes ``$first`` and ``$after`` and selects
        ``pageInfo { hasNextPage endCursor }`` and ``edges { node {...} }`` at ``path``."""
        after = None
        while True:
            data = self.execute(query, {**variables, "first": page, "after": after})
            conn = data
            for key in path:
                conn = conn[key]
            for edge in conn["edges"]:
                yield edge["node"]
            if not conn["pageInfo"]["hasNextPage"]:
                return
            after = conn["pageInfo"]["endCursor"]

    def upload(self, query: str, variables: dict, file_var: str,
               filename: str, content: bytes, content_type: str) -> dict[str, Any]:
        """GraphQL multipart request (variables[file_var] carries the file)."""
        return self.execute(query, {**variables, file_var: None},
                            files={file_var: (filename, content, content_type)})


def _never_sent(exc: Exception) -> bool:
    """True when the connection was never established (refused, DNS), so nothing reached Saleor."""
    text = repr(exc)
    return "NewConnectionError" in text or "Connection refused" in text or "Name or service not known" in text
