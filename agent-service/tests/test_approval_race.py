import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from app import computers, db, runs
from tests.conftest import OWNER


async def seed(fdb, status="waiting_approval", **card):
    await fdb.insert("runs", {"id": "r", "status": status})
    await fdb.insert("approvals", {"id": "a", "owner_id": OWNER, "thread_id": "t", "run_id": "r",
                                   "tool_name": "ask_user", "kind": "question", **card})


async def test_concurrent_answers_only_resume_once(api, env, monkeypatch):
    fdb, _ = env
    await seed(fdb)
    resume = AsyncMock()
    monkeypatch.setattr(runs, "resume", resume)
    barrier = asyncio.Barrier(2)

    async def race(table, match, values):
        if table == "approvals":
            await asyncio.wait_for(barrier.wait(), timeout=3)
        return await fdb.update(table, match, values)

    monkeypatch.setattr(db, "update", race)
    replies = await asyncio.gather(*(api.post("/approvals/a", json={"action": "answer", "answer": answer})
                                     for answer in ("one", "two")))
    assert sorted(r.status_code for r in replies) == [200, 409]
    winner = ("one", "two")[next(i for i, r in enumerate(replies) if r.status_code == 200)]
    assert fdb.rows("approvals")[0]["answer"] == winner
    assert [m["text"] for m in fdb.rows("messages")] == [winner]
    assert len(fdb.rows("activity", type="approval_decision")) == 1
    resume.assert_awaited_once()
    assert resume.await_args.args[1]["answer"] == winner


@pytest.mark.parametrize("run_status,winner", [("waiting_approval", "expired"), ("failed", "approved")])
async def test_expiry_and_decision_cannot_overwrite_each_other(api, env, monkeypatch, run_status, winner):
    fdb, _ = env
    await seed(fdb, run_status, kind="approval", tool_name="computer_run", draft={"sudo": True, "cmd": "test"})
    stash, resume = Mock(), AsyncMock()
    monkeypatch.setattr(computers, "stash_password", stash)
    monkeypatch.setattr(runs, "resume", resume)

    async def race(table, match, values):
        await fdb.update("approvals", {"id": "eq.a"}, {"status": winner})
        return await fdb.update(table, match, values)

    monkeypatch.setattr(db, "update", race)
    response = await api.post("/approvals/a", json={"action": "approve", "secret": "dummy"})
    assert response.status_code == 409
    assert fdb.rows("approvals")[0]["status"] == winner
    assert not fdb.rows("activity")
    stash.assert_not_called()
    resume.assert_not_awaited()
