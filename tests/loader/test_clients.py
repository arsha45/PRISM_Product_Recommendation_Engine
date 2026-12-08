import json

import pytest
import requests

from src.loader import id_map
from src.loader.saleor_client import SaleorAmbiguous, SaleorClient, SaleorError, SaleorMutationError


class Resp:
    def __init__(self, status=200, payload=None):
        self.status_code, self._payload, self.text = status, payload, json.dumps(payload)
        self.headers = {"content-type": "application/json"}

    def json(self):
        if self._payload is None:
            raise ValueError
        return self._payload


class FakeSession:
    def __init__(self, answers):
        self.answers, self.calls, self.headers = list(answers), [], {}

    def post(self, url, **kw):
        self.calls.append(kw)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def client(answers):
    s = FakeSession(answers)
    return SaleorClient("http://x/graphql/", "tok", session=s, sleep=lambda _: None), s


def test_query_retries_then_succeeds():
    c, s = client([Resp(502), requests.ReadTimeout(), Resp(200, {"data": {"shop": 1}})])
    assert c.execute("query Shop { shop { name } }") == {"shop": 1}
    assert len(s.calls) == 3


def test_query_gives_up():
    c, _ = client([Resp(503)] * 4)
    with pytest.raises(SaleorError, match="gave up after 4"):
        c.execute("query Shop { shop { name } }")


def test_mutation_ambiguous_on_read_timeout_and_502():
    c, _ = client([requests.ReadTimeout()])
    with pytest.raises(SaleorAmbiguous):
        c.execute("mutation M { x }")
    c, _ = client([Resp(502)])
    with pytest.raises(SaleorAmbiguous):
        c.execute("mutation M { x }")


def test_mutation_retries_when_not_applied():
    c, s = client([Resp(429), requests.ConnectTimeout(), Resp(200, {"data": {"m": {"errors": []}}})])
    assert c.mutate("mutation M { m }", {}, "m") == {"errors": []}
    assert len(s.calls) == 3


def test_graphql_and_mutation_errors():
    c, _ = client([Resp(200, {"errors": [{"message": "boom"}]})])
    with pytest.raises(SaleorError, match="boom"):
        c.execute("query Q { a }")
    c, _ = client([Resp(200, {"data": {"m": {"errors": [{"field": "slug", "code": "UNIQUE", "message": "taken"}]}}})])
    with pytest.raises(SaleorMutationError, match="slug UNIQUE taken"):
        c.mutate("mutation M { m }", {}, "m")


def test_multipart_upload_shape():
    c, s = client([Resp(200, {"data": {"productMediaCreate": {"media": {"id": "M1"}, "errors": []}}})])
    c.upload("mutation Up($product: ID!, $image: Upload!) { x }", {"product": "P"}, "image", "a.jpg", b"img", "image/jpeg")
    kw = s.calls[0]
    ops = json.loads(kw["data"]["operations"])
    assert ops["variables"] == {"product": "P", "image": None}
    assert json.loads(kw["data"]["map"]) == {"image": ["variables.image"]}
    assert kw["files"]["image"] == ("a.jpg", b"img", "image/jpeg")


def test_paginate():
    page = lambda nodes, more: Resp(200, {"data": {"things": {"edges": [{"node": n} for n in nodes],
                                                              "pageInfo": {"hasNextPage": more, "endCursor": "c"}}}})
    c, s = client([page([1, 2], True), page([3], False)])
    assert list(c.paginate("query T($first: Int, $after: String) { things }", {}, ["things"], page=2)) == [1, 2, 3]
    assert s.calls[1]["json"]["variables"]["after"] == "c"


def test_id_map_upsert(tmp_path):
    p = tmp_path / "id_map.csv"
    id_map.upsert(p, {"b": {"product_id": "1", "saleor_variant_id": "V2"}, "a": {"product_id": "1"}}, "c1")
    id_map.upsert(p, {"a": {"odoo_product_id": 7}}, "c1")
    rows = id_map.load(p)
    assert list(rows) == ["a", "b"] and rows["a"]["odoo_product_id"] == "7" and rows["a"]["product_id"] == "1"
    assert p.read_text().splitlines()[0] == ",".join(id_map.COLUMNS)
