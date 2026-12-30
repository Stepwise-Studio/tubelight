"""No external service needed. Set TL_TEST_PG to opt into a disposable Postgres test."""
import asyncio
import os
from unittest.mock import AsyncMock

import pytest

from app import background, main


async def test_transaction_pooler_rejected():
    with pytest.raises(RuntimeError, match="session-mode"):
        async with background.ownership("postgresql://localhost:6543/test", []):
            pytest.fail("transaction pooling cannot hold session locks")


async def test_session_loss_cancels_workers(monkeypatch):
    conn = AsyncMock()
    conn.execute.side_effect = ConnectionError()
    worker = asyncio.create_task(asyncio.Event().wait())
    monkeypatch.setattr(background.asyncio, "sleep", AsyncMock())
    await background._watch(conn, [worker])
    with pytest.raises(asyncio.CancelledError):
        await worker


@pytest.fixture
async def offline(monkeypatch):
    for module, name in [(main.vault, "reconcile_uploads"), (main.memory, "init"), (main.memory, "close"), (main.mem, "setup"),
                         (main.runs, "sweep_orphans"), (main.usage, "flush"), (main, "_warm_catalog"),
                         (main.push, "recover"), (main.push, "shutdown"), (main.events, "recover_received"), (main.events, "schedule_loop")]:
        monkeypatch.setattr(module, name, AsyncMock(), raising=False)
    for module, name in [(main.sandbox, "available"), (main.browser, "available"), (main.mem, "ready")]:
        monkeypatch.setattr(module, name, lambda: False)
    monkeypatch.setattr(main.runs, "tasks", {})
    monkeypatch.setattr(main.config, "SUPABASE_DB_URL", "postgresql://localhost:6543/test")
    monkeypatch.delenv("BACKGROUND_DB_URL", raising=False)
    monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", lambda *args: None)


async def test_secondary_skips_ownership_and_recovery(offline, monkeypatch):
    monkeypatch.setenv("BACKGROUND", "0")
    async with main.lifespan(main.app):
        main.push.recover.assert_not_called()
        main.runs.sweep_orphans.assert_not_called()
        main.events.schedule_loop.assert_not_called()
    main.memory.close.assert_awaited_once()


async def test_guard_failure_stops_before_recovery(offline, monkeypatch):
    monkeypatch.setenv("BACKGROUND", "1")
    with pytest.raises(RuntimeError, match="session-mode"):
        async with main.lifespan(main.app):
            pytest.fail("must not start")
    main.runs.sweep_orphans.assert_not_called()
    main.push.recover.assert_not_called()
    main.memory.close.assert_awaited_once()


@pytest.mark.skipif(not os.getenv("TL_TEST_PG"), reason="requires disposable Postgres")
async def test_session_override_excludes_second_owner_then_releases(offline, monkeypatch):
    dsn = os.environ["TL_TEST_PG"]
    monkeypatch.setenv("BACKGROUND", "1")
    monkeypatch.setenv("BACKGROUND_DB_URL", dsn)
    async with main.lifespan(main.app):
        main.push.recover.assert_awaited_once()
        main.runs.sweep_orphans.assert_awaited_once()
        main.events.recover_received.assert_awaited_once()
        with pytest.raises(RuntimeError, match="Another server"):
            async with background.ownership(dsn, []):
                pytest.fail("duplicate owner")
    async with background.ownership(dsn, []):
        pass


@pytest.mark.skipif(not os.getenv("TL_TEST_PG"), reason="requires disposable Postgres")
async def test_monitor_detects_released_session_lock(monkeypatch):
    worker = asyncio.create_task(asyncio.Event().wait())
    async with await background.AsyncConnection.connect(os.environ["TL_TEST_PG"], autocommit=True) as conn:
        await conn.execute("SELECT pg_advisory_lock(%s)", (background._LOCK,))
        polls = 0

        async def poll(_):
            nonlocal polls
            polls += 1
            if polls == 2:
                await conn.execute("SELECT pg_advisory_unlock_all()")

        monkeypatch.setattr(background.asyncio, "sleep", poll)
        await asyncio.wait_for(background._watch(conn, [worker]), timeout=3)
        with pytest.raises(asyncio.CancelledError):
            await worker
        assert polls == 2


@pytest.mark.parametrize("opt_in,background", [("0", "0"), ("1", "1"), ("1", "0")])
async def test_volatile_service_requires_explicit_development_and_no_workers(offline, monkeypatch, opt_in, background):
    monkeypatch.setattr(main.config, "SUPABASE_DB_URL", "")
    monkeypatch.setenv("TL_DEV_VOLATILE", opt_in)
    monkeypatch.setenv("BACKGROUND", background)
    if (opt_in, background) == ("1", "0"):
        async with main.lifespan(main.app):
            main.memory.init.assert_awaited_once()
    else:
        with pytest.raises(RuntimeError, match="SUPABASE_DB_URL"):
            async with main.lifespan(main.app):
                pytest.fail("unexpected volatile startup")
        main.memory.init.assert_not_awaited()
    main.runs.sweep_orphans.assert_not_awaited()


@pytest.mark.parametrize("worker", ["schedule", "memory"])
async def test_background_cycle_pauses_during_checkpoint_outage(monkeypatch, worker):
    from app import events, mem, memory, repo
    from types import SimpleNamespace

    monkeypatch.setattr(memory, "db_ok", True)
    probe = AsyncMock(return_value=False)
    monkeypatch.setattr(memory, "database_ready", probe)
    monkeypatch.setattr(repo, "tick", AsyncMock())
    monkeypatch.setattr(events, "tick", AsyncMock())
    pool = AsyncMock()
    monkeypatch.setattr(mem, "_pool", pool)
    sleeps = [asyncio.CancelledError()] if worker == "schedule" else [None, asyncio.CancelledError()]
    module = events if worker == "schedule" else mem
    monkeypatch.setattr(module, "asyncio", SimpleNamespace(sleep=AsyncMock(side_effect=sleeps)))
    with pytest.raises(asyncio.CancelledError):
        await (events.schedule_loop() if worker == "schedule" else mem.loop())
    probe.assert_awaited_once()
    repo.tick.assert_not_awaited()
    events.tick.assert_not_awaited()
    pool.connection.assert_not_called()
