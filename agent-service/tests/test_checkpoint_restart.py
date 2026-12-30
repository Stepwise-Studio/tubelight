"""Reconnect to a disposable PostgreSQL checkpoint store after dispatch interruption."""
import os
from uuid import uuid4

import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app import db, memory, runs
from tests.conftest import ai, settle, teammate


@pytest.mark.skipif(not os.environ.get("TL_TEST_PG"), reason="needs disposable PostgreSQL")
@pytest.mark.parametrize("after_release", [False, True])
async def test_reconnect_at_dispatch_boundary(api, env, monkeypatch, after_release):
    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    thread = "dm:" + dev["id"]
    dsn = os.environ["TL_TEST_PG"]
    update = db.update

    async def stop_at_checkpoint(table, match, values):
        if table == "runs" and values == {"dispatch_claim": None}:
            if after_release:
                await update(table, match, values)
            return []
        return await update(table, match, values)

    async with AsyncPostgresSaver.from_conn_string(dsn) as first:
        await first.setup()
        with monkeypatch.context() as patch:
            patch.setattr(memory, "checkpointer", first)
            patch.setattr(db, "update", stop_at_checkpoint)
            response = await api.post(f"/threads/{thread}/messages",
                                      json={"client_id": str(uuid4()), "text": "Resume once"})
            response.raise_for_status()
            await settle()
            [run] = fdb.rows("runs")
            assert run["status"] == "running" and bool(run["dispatch_claim"]) != after_release
            assert not fake.calls

    async with AsyncPostgresSaver.from_conn_string(dsn) as second:
        monkeypatch.setattr(memory, "checkpointer", second)
        fake.script = [ai("Resumed.")]
        await runs.sweep_orphans()
        await settle()
        await runs.sweep_orphans()
        assert len(fake.calls) == 1
        assert [m["text"] for m in fdb.rows("messages", sender_type="teammate")] == ["Resumed."]
        assert fdb.rows("runs")[0]["status"] == "done"


@pytest.mark.skipif(not os.environ.get("TL_TEST_PG"), reason="needs disposable PostgreSQL")
async def test_reconnect_after_answer_before_resume(api, env, monkeypatch):
    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    thread = "dm:" + dev["id"]
    dsn = os.environ["TL_TEST_PG"]
    fake.script = [ai(calls=[("ask_user", {"question": "Which tone?", "options": ["Playful", "Formal"]})]),
                   ai("Going playful.")]

    async def interrupted(*args):
        pass

    async with AsyncPostgresSaver.from_conn_string(dsn) as first:
        await first.setup()
        with monkeypatch.context() as patch:
            patch.setattr(memory, "checkpointer", first)
            patch.setattr(runs, "resume", interrupted)
            response = await api.post(f"/threads/{thread}/messages",
                                      json={"client_id": str(uuid4()), "text": "Draft a post"})
            response.raise_for_status()
            await settle()
            [card] = fdb.rows("approvals", kind="question")
            response = await api.post(f"/approvals/{card['id']}", json={"action": "answer", "answer": "Playful"})
            response.raise_for_status()
            assert fdb.rows("approvals")[0]["resume_action"] == "answer"

    async with AsyncPostgresSaver.from_conn_string(dsn) as second:
        monkeypatch.setattr(memory, "checkpointer", second)
        await runs.sweep_orphans()
        await settle()
        await runs.sweep_orphans()
        await settle()
        assert fdb.rows("runs")[0]["status"] == "done"
        assert fdb.rows("approvals")[0]["resume_action"] is None
        assert [m["text"] for m in fdb.rows("messages", sender_type="user")] == ["Draft a post", "Playful"]
        assert [m["text"] for m in fdb.rows("messages", sender_type="teammate", kind="text")] == ["Going playful."]


@pytest.mark.skipif(not os.environ.get("TL_TEST_PG"), reason="needs disposable PostgreSQL")
async def test_write_gate_recovers_when_checkpoint_table_returns(api, env, monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from psycopg import AsyncConnection

    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    url = f"/threads/dm:{dev['id']}/messages"
    body = {"client_id": "checkpoint-outage", "text": "deliver once"}
    async with await AsyncConnection.connect(os.environ["TL_TEST_PG"]) as conn:
        async with conn.transaction(force_rollback=True):
            await conn.execute("create schema if not exists langgraph")
            await conn.execute("create table if not exists langgraph.checkpoints (id int)")
            await conn.execute("alter table langgraph.checkpoints rename to unavailable_fixture")

            @asynccontextmanager
            async def connection():
                async with conn.transaction():
                    yield conn

            monkeypatch.setattr(memory, "_pool", SimpleNamespace(connection=connection))
            monkeypatch.setattr(memory, "db_ok", True)
            response = await api.post(url, json=body)
            assert response.status_code == 503 and response.headers["retry-after"] == "5"
            assert not fdb.rows("messages") and not fdb.rows("runs") and not fake.calls
            assert not (await api.get("/health")).json()["db"]
            await conn.execute("alter table langgraph.unavailable_fixture rename to checkpoints")
            fake.script = [ai("Back online.")]
            (await api.post(url, json=body)).raise_for_status()
            await settle()
            assert len(fake.calls) == 1 and len(fdb.rows("runs")) == 1


@pytest.mark.skipif(not os.environ.get("TL_TEST_PG"), reason="needs disposable PostgreSQL")
@pytest.mark.parametrize("stop", ["event", "insert", "claim", "release", "receipt"])
@pytest.mark.parametrize("source", ["schedule", "app"])
@pytest.mark.parametrize("redeliveries", range(1, 11))
async def test_automation_reconnect_once(env, monkeypatch, stop, source, redeliveries):
    from app import automations, events
    from tests.conftest import OWNER
    from tests.test_automations import day

    fdb, fake = env
    ivy = teammate(fdb, "ivy", "email")
    await automations.create(OWNER, ivy, None, name="Daily", instructions="Read inbox",
                             cron="0 8 * * *", tz="UTC", when="daily")
    if source == "app":
        [rule] = fdb.rows("event_rules")
        rule.update(event_type="app", match={"trigger_id": "mail", "tz": "UTC"})

    async def deliver():
        if source == "app":
            await events.receive_app(OWNER, "mail", "new_mail", "gmail", {"subject": "Digest"}, "delivery")
        else:
            await events.tick(day(2, 8, 1))

    dsn = os.environ["TL_TEST_PG"]
    update = db.update

    async def interrupt(table, match, values):
        if table == "events" and stop == "receipt":
            return []
        if table == "runs" and stop == "insert" and values.get("dispatch_claim"):
            return []
        if table == "runs" and values == {"dispatch_claim": None}:
            if stop == "release":
                await update(table, match, values)
            if stop in ("claim", "release"):
                return []
        return await update(table, match, values)

    async def lost(*args, **kwargs):
        raise RuntimeError("simulated interruption")

    fake.script = [ai("Daily digest")]
    async with AsyncPostgresSaver.from_conn_string(dsn) as first:
        await first.setup()
        with monkeypatch.context() as patch:
            patch.setattr(memory, "checkpointer", first)
            patch.setattr(db, "update", interrupt)
            if stop == "event":
                patch.setattr(runs, "start", lost)
            if source == "app" and stop == "event":
                with pytest.raises(RuntimeError, match="simulated interruption"):
                    await deliver()
            else:
                await deliver()
            await settle()
            assert len(fake.calls) == int(stop == "receipt")

    async with AsyncPostgresSaver.from_conn_string(dsn) as second:
        monkeypatch.setattr(memory, "checkpointer", second)
        for _ in range(2):
            await runs.sweep_orphans()
            await events.recover_received()
            await settle()
        for _ in range(redeliveries):
            await deliver()
        await settle()
        [event] = fdb.rows("events")
        [run] = fdb.rows("runs")
        assert event["run_id"] == event["id"] == run["id"]
        assert run["status"] == "done" and len(fake.calls) == 1
        [reply] = fdb.rows("messages", sender_type="teammate")
        assert reply["meta"]["event_type"] == "automation:Daily"
