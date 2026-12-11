"""verify's outbox check after D-20: women rows are expected, crossing channels is not."""

import json

from src.shop_load.verify import outbox_problems

WOMEN_SKUS = {"100100477832326"}


def row(sku, banner, *slugs, as_text=False):
    payload = {"banner": banner, "channels": [{"channel_slug": s, "price_inr": 2599} for s in slugs]}
    return {"idem_key": f"product:{sku}:2026-12-09T10:00:00", "payload": json.dumps(payload) if as_text else payload}


def test_women_rows_for_women_only_pass():
    rows = [row("100100477832326", "women", "women"),            # loader product edited in Odoo
            row("odoo-new-1", "women", "women", as_text=True),   # women product added in Odoo later
            row("GROC-1", "prism", "online", "fmcg")]
    assert outbox_problems(rows, WOMEN_SKUS) == (2, [])


def test_women_row_with_another_channel_fails():
    rows = [row("100100477832326", "women", "women", "online"),
            row("100100477832326", "prism", "online", "social", "outlet")]   # women SKU without the women banner
    women, bad = outbox_problems(rows, WOMEN_SKUS)
    assert women == 2 and len(bad) == 2


def test_other_product_in_women_channel_fails():
    women, bad = outbox_problems([row("GROC-1", "prism", "online", "women")], WOMEN_SKUS)
    assert women == 0 and bad == ["product:GROC-1:2026-12-09T10:00:00"]


def test_missing_payload_is_not_a_women_listing():
    assert outbox_problems([{"idem_key": "product:GROC-2:x", "payload": False}], WOMEN_SKUS) == (0, [])
