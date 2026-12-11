"""shop_load/saleor/media.py: uploads, colour images, re-runs."""

import copy
import json

import pytest

from src.clients.saleor_admin import SaleorAmbiguous
from src.shop_load.plan.build_plan import build_plan
from src.shop_load.saleor.media import process_product, todo_for


@pytest.fixture
def cfg(config):
    c = copy.deepcopy(config)
    c["saleor"].update(warehouse_slug="dc", shipping_zone="India")
    c["odoo"]["warehouse_code"] = "S010"
    return c

@pytest.fixture
def plan(rows, alts, cfg):
    return build_plan(rows, cfg, alts)

class FakeSaleor:
    def __init__(self, ambiguous_on=()):
        self.media, self.meta, self.assigned, self.n = [], [], [], 0
        self.ambiguous_on = set(ambiguous_on)

    def upload(self, query, variables, file_var, filename, content, ctype):
        self.n += 1
        mid = f"M{self.n}"
        self.media.append(mid)
        if self.n in self.ambiguous_on:
            raise SaleorAmbiguous("timeout")
        return {"productMediaCreate": {"media": {"id": mid}, "errors": []}}

    def execute(self, query, variables):
        return {"product": {"media": [{"id": m} for m in self.media]}}

    def mutate(self, query, variables, root):
        if root == "updatePrivateMetadata":
            self.meta.append(json.loads(variables["input"][0]["value"]))
        else:
            self.assigned.append((variables["mediaId"], variables["variantId"]))
        return {"errors": []}

class FakeDownloader:
    def get(self, url):
        return b"img", "jpg"

def product_node(p, media_meta=None, media=()):
    return {"id": "P", "media": [{"id": m} for m in media],
            "privateMetadata": [{"key": "prism.media", "value": json.dumps(media_meta)}] if media_meta else [],
            "variants": [{"id": "VAR-" + v.sku, "sku": v.sku, "media": []} for v in p.variants]}

def test_media_upload_saves_after_every_image_and_assigns_colours(plan):
    p = plan.products[0]  # 2 images; first is "in Blue" -> 3 blue variants
    s = FakeSaleor()
    res = process_product(s, FakeDownloader(), p, product_node(p))
    assert res == {"uploaded": 2, "assigned": 3, "errors": []}
    assert s.meta == [{"https://x/a.jpg": "M1"}, {"https://x/a.jpg": "M1", "https://x/b.jpg": "M2"}]
    assert sorted(s.assigned) == [("M1", "VAR-s3"), ("M1", "VAR-s4"), ("M1", "VAR-s5")]

def test_media_skips_known_and_adopts_ambiguous_upload(plan):
    p = plan.products[0]
    node = product_node(p, {"https://x/a.jpg": "M0"}, media=["M0"])
    s = FakeSaleor(ambiguous_on={1})
    res = process_product(s, FakeDownloader(), p, node)
    assert res["uploaded"] == 1 and not res["errors"] and s.n == 1  # no duplicate upload
    assert s.meta[-1] == {"https://x/a.jpg": "M0", "https://x/b.jpg": "M1"}
    t = todo_for(p, node)
    assert [i.url for i in t.uploads] == ["https://x/b.jpg"] and len(t.assigns) == 3
