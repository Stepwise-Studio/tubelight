"""Run with TL_TEST_PG pointing at disposable Postgres. Uses its own schema and no live push provider."""
import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from app import memory, push


@pytest.mark.skipif(not os.getenv("TL_TEST_PG"), reason="requires disposable Postgres")
async def test_postgres_reopens_pending_replies_and_respects_persisted_mutes(monkeypatch):
    from langgraph.store.postgres import AsyncPostgresStore
    from psycopg import AsyncConnection, sql
    from psycopg.rows import dict_row

    dsn = os.environ["TL_TEST_PG"]
    schema = sql.Identifier("push_drill_" + uuid.uuid4().hex)
    owner, muted = str(uuid.uuid4()), str(uuid.uuid4())
    send = AsyncMock()
    monkeypatch.setattr(push, "_send", send)
    monkeypatch.setattr(push, "_pending", {})
    monkeypatch.setattr(push, "_tasks", set())
    monkeypatch.setattr(push, "BUNDLE_S", 3600)

    @asynccontextmanager
    async def session():
        async with await AsyncConnection.connect(dsn, autocommit=True, row_factory=dict_row) as conn:
            await conn.execute(sql.SQL("SET search_path TO {}").format(schema))
            store = AsyncPostgresStore(conn)
            await store.setup()
            monkeypatch.setattr(memory, "store", store)
            try:
                yield store
            finally:
                await push.shutdown()

    async with await AsyncConnection.connect(dsn, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            async with session() as first:
                await push.notify(owner, "One", "keep me", "dm:a")
                await push.notify(muted, "Two", "mute me", "dm:a")
                await push.set_prefs(muted, mode="off")
                assert len(await first.asearch(push.QUEUE)) == 2
            send.assert_not_awaited()
            assert not push._pending
            monkeypatch.setattr(push, "BUNDLE_S", 0)
            async with session() as restarted:
                assert len(await restarted.asearch(push.QUEUE)) == 2
                await push.recover()
                await asyncio.wait_for(asyncio.gather(*push._tasks), timeout=10)
                send.assert_awaited_once()
                recipient, payload = send.await_args.args
                assert recipient == owner and payload["body"] == "keep me"
                assert not await restarted.asearch(push.QUEUE)
            async with session():
                await push.recover()
                assert not push._pending
                send.assert_awaited_once()
        finally:
            await admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
