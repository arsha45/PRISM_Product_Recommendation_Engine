"""Odoo XML-RPC client (pattern: prism-sync ``prism_sync/odoo_xmlrpc.py`` OdooClient).

Reads (search, search_read, read, search_count) are retried on connection errors with
exponential backoff; writes are not (a re-run of the step repairs a failed write).
Logs model, method and timing at DEBUG; never the API key or values.
"""

from __future__ import annotations

import logging
import socket
import time
import xmlrpc.client
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

READ_METHODS = {"search", "search_read", "read", "search_count", "fields_get", "get_param", "check_object_reference"}


class _TimeoutTransport(xmlrpc.client.Transport):
    def __init__(self, timeout: float):
        super().__init__()
        self._timeout = timeout

    def make_connection(self, host):
        conn = super().make_connection(host)
        conn.timeout = self._timeout
        return conn


class _TimeoutSafeTransport(xmlrpc.client.SafeTransport):
    def __init__(self, timeout: float):
        super().__init__()
        self._timeout = timeout

    def make_connection(self, host):
        conn = super().make_connection(host)
        conn.timeout = self._timeout
        return conn


class OdooClient:
    def __init__(self, url: str, db: str, login: str, api_key: str, *, timeout: float = 600,
                 attempts: int = 4, backoff: float = 2.0, sleep: Callable[[float], None] = time.sleep):
        url = url.rstrip("/")
        transport = _TimeoutSafeTransport if url.startswith("https://") else _TimeoutTransport
        self.db, self._key, self.attempts, self.backoff, self.sleep = db, api_key, attempts, backoff, sleep
        common = xmlrpc.client.ServerProxy(f"{url}/xmlrpc/2/common", transport=transport(timeout),
                                           allow_none=True, use_builtin_types=True)
        self.uid = common.authenticate(db, login, api_key, {})
        if not self.uid:
            raise RuntimeError("Odoo authentication failed; check ODOO_URL, ODOO_DB, ODOO_USER, ODOO_API_KEY")
        self._models = xmlrpc.client.ServerProxy(f"{url}/xmlrpc/2/object", transport=transport(timeout),
                                                 allow_none=True, use_builtin_types=True)

    def call(self, model: str, method: str, *args: Any, **kwargs: Any) -> Any:
        retry = method in READ_METHODS
        for attempt in range(1, self.attempts + 1):
            started = time.monotonic()
            try:
                result = self._models.execute_kw(self.db, self.uid, self._key, model, method, list(args), kwargs)
            except (ConnectionError, socket.timeout, TimeoutError, xmlrpc.client.ProtocolError) as exc:
                if not retry or attempt >= self.attempts:
                    raise
                wait = self.backoff * 2 ** (attempt - 1)
                logger.debug("odoo %s.%s: %s; retry %d in %.1fs", model, method, type(exc).__name__, attempt, wait)
                self.sleep(wait)
                continue
            logger.debug("odoo %s.%s %d ms", model, method, int((time.monotonic() - started) * 1000))
            return result
        raise AssertionError("unreachable")

    # convenience -----------------------------------------------------
    def search_read(self, model: str, domain: list, fields: list[str], *, limit: int = 0,
                    order: str | None = None, active_test: bool = True) -> list[dict]:
        kw: dict[str, Any] = {"fields": fields, "limit": limit}
        if order:
            kw["order"] = order
        if not active_test:
            kw["context"] = {"active_test": False}
        return self.call(model, "search_read", domain, **kw)

    def read(self, model: str, ids: list[int], fields: list[str]) -> list[dict]:
        return self.call(model, "read", ids, fields=fields) if ids else []

    def search(self, model: str, domain: list, *, limit: int = 0, active_test: bool = True) -> list[int]:
        kw: dict[str, Any] = {"limit": limit}
        if not active_test:
            kw["context"] = {"active_test": False}
        return self.call(model, "search", domain, **kw)

    def search_count(self, model: str, domain: list, *, active_test: bool = True) -> int:
        kw = {} if active_test else {"context": {"active_test": False}}
        return self.call(model, "search_count", domain, **kw)

    def create(self, model: str, values: dict | list[dict], context: dict | None = None):
        kw = {"context": context} if context else {}
        return self.call(model, "create", values, **kw)

    def write(self, model: str, ids: list[int], values: dict) -> bool:
        if not ids:
            return True
        return self.call(model, "write", ids, values)

    def unlink(self, model: str, ids: list[int]) -> bool:
        return self.call(model, "unlink", ids) if ids else True

    def get_param(self, key: str) -> str | bool:
        return self.call("ir.config_parameter", "get_param", key)


def chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]
