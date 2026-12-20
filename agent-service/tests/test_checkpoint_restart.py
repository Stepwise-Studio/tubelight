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
