import asyncio
import gc
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app import db, main, runs


async def test_repeated_failed_writes_surface_then_age_out(monkeypatch):
    now = [0]
    monkeypatch.setattr(db, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(db, "_failures", {"activity": deque(maxlen=3)})
    monkeypatch.setattr(db, "insert", AsyncMock(side_effect=db.DBError("offline")))
    for _ in range(2):
        await db.activity("fixture", "event")
    assert not (await main.health())["activity_degraded"]
    await db.activity("fixture", "event")
    assert (await main.health())["activity_degraded"]
    now[0] = 61
    assert not (await main.health())["activity_degraded"]


async def test_thread_locks_remain_while_held_and_are_reclaimed():
    async with runs._locks.setdefault("held", asyncio.Lock()):
        gc.collect()
        assert runs._locks["held"].locked()
    for i in range(1000):
        async with runs._locks.setdefault(f"fixture-{i}", asyncio.Lock()):
            pass
    gc.collect()
    assert "held" not in runs._locks
    assert not any(k.startswith("fixture-") for k in runs._locks)
