"""embeddings/memory_guard.py: pause, then stop cleanly on low RAM."""

from __future__ import annotations


def test_memory_guard_pauses_then_stops():
    import pytest

    from src.embeddings.memory_guard import LowMemory, wait_for_memory
    readings = iter([1.0, 1.5, 3.0])
    slept = []
    wait_for_memory(2.5, 60, 5, available=lambda: next(readings), sleep=slept.append)
    assert slept == [60, 60]                                   # paused twice, then enough RAM
    with pytest.raises(LowMemory, match="stopped safely"):
        wait_for_memory(2.5, 60, 2, available=lambda: 1.0, sleep=lambda s: None)
