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


async def test_health_checks_live_checkpoint_pool_and_recovers(monkeypatch):
    from contextlib import asynccontextmanager

    execute = AsyncMock(side_effect=[OSError("offline"), None])

    @asynccontextmanager
    async def connection():
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(main.memory, "_pool", SimpleNamespace(connection=connection))
    monkeypatch.setattr(main.memory, "db_ok", False)
    assert not (await main.health())["db"]
    execute.assert_not_awaited()
    monkeypatch.setattr(main.memory, "db_ok", True)
    assert not (await main.health())["db"]
    assert (await main.health())["db"]
    assert execute.await_count == 2
