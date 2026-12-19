"""Retry sends against the same uniqueness constraints as Postgres."""
import asyncio

import pytest

from app import db, runs
from tests.conftest import OWNER


@pytest.fixture
async def sends(env, monkeypatch):
    fdb, _ = env
    for thread in ("one", "two"):
        await fdb.insert("threads", {"id": thread, "owner_id": OWNER})
    spawned = []

    def spawn(run_id, coro):
        spawned.append(run_id)
        coro.close()

    monkeypatch.setattr(runs, "_spawn", spawn)
    return fdb, spawned


URL = "/threads/one/messages"
BODY = {"client_id": "local-abc-1", "text": "Hello"}


async def test_replay_scope_and_payload(api, sends):
    fdb, spawned = sends
    first = await api.post(URL, json=BODY)
    assert first.status_code == 200
    assert (await api.post(URL, json=BODY)).json() == first.json()
    for change in ({"text": "different"}, {"apps": ["gmail"]}, {"voice_task": True}):
        assert (await api.post(URL, json={**BODY, **change})).status_code == 409
    assert (await api.post("/threads/two/messages", json=BODY)).status_code == 200
    assert len(fdb.rows("messages")) == len(spawned) == 2


async def test_unkeyed_sends_still_repeat(api, sends):
    fdb, spawned = sends
    for _ in range(2):
        assert (await api.post(URL, json={"text": "Hello"})).status_code == 200
    assert len(fdb.rows("messages")) == len(spawned) == 2


async def test_concurrent_replays(api, sends, monkeypatch):
    fdb, spawned = sends
    rpc = db.rpc
    barrier = asyncio.Barrier(2)

    async def race(name, args):
        await asyncio.wait_for(barrier.wait(), timeout=3)
        return await rpc(name, args)

    monkeypatch.setattr(db, "rpc", race)
    a, b = await asyncio.gather(api.post(URL, json=BODY), api.post(URL, json=BODY))
    assert a.status_code == b.status_code == 200
    assert a.json() == b.json()
    assert len(fdb.rows("messages")) == len(fdb.rows("runs")) == len(spawned) == 1


async def test_atomic_failure_leaves_no_partial_message_or_run(api, sends, monkeypatch):
    fdb, spawned = sends
    rpc = db.rpc
    async def fail(*args):
        raise db.DBError("transaction failed")
    monkeypatch.setattr(db, "rpc", fail)
    assert (await api.post(URL, json=BODY)).status_code == 502
    assert not fdb.rows("messages") and not fdb.rows("runs") and not spawned
    monkeypatch.setattr(db, "rpc", rpc)
    replay = await api.post(URL, json=BODY)
    assert replay.status_code == 200
    assert len(fdb.rows("messages")) == len(fdb.rows("runs")) == len(spawned) == 1
    assert fdb.rows("messages")[0]["run_id"] == replay.json()["run_id"] == spawned[0]


async def test_commit_before_dispatch_recovered_once(api, sends, monkeypatch):
    fdb, spawned = sends
    with monkeypatch.context() as patch:
        async def stopped(*args):
            pass
        patch.setattr(runs, "dispatch", stopped)
        receipt = (await api.post(URL, json=BODY)).json()
    run = fdb.rows("runs")[0]
    assert run["dispatch_pending"] and not spawned
    message = fdb.rows("messages")[0]
    await asyncio.gather(runs.sweep_orphans(), runs.dispatch(message, None))
    assert spawned == [receipt["run_id"]]
    assert not fdb.rows("runs")[0]["dispatch_pending"]
    assert (await api.post(URL, json=BODY)).json() == receipt
    assert len(spawned) == 1


async def test_cancelled_run_cannot_be_claimed(api, sends):
    fdb, spawned = sends
    await api.post(URL, json=BODY)
    await db.update("runs", {"id": "eq." + spawned[0]}, {"status": "cancelled", "dispatch_pending": True})
    await runs.dispatch(fdb.rows("messages")[0], None)
    assert len(spawned) == 1


async def test_failed_recovery_cannot_finish_another_workers_claim(api, sends, monkeypatch):
    fdb, spawned = sends
    dispatch = runs.dispatch

    async def stopped(*args):
        pass

    monkeypatch.setattr(runs, "dispatch", stopped)
    receipt = (await api.post(URL, json=BODY)).json()

    async def lose_race(message, teammate_id):
        await dispatch(message, teammate_id)
        raise TimeoutError("second worker failed preparing the prompt")

    monkeypatch.setattr(runs, "dispatch", lose_race)
    await runs.sweep_orphans()
    assert spawned == [receipt["run_id"]]
    assert fdb.rows("runs")[0]["status"] == "running"
    assert not fdb.rows("activity", type="run_end")
