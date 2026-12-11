"""sync/watch.py: schedule and loop."""

from datetime import datetime

import pytest

from src.sync import watch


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
