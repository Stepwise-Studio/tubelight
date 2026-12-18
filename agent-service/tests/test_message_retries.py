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

    async def unique_insert(table, row):
        if table == "messages" and row.get("client_id"):
            if fdb.rows(table, **{k: row[k] for k in ("owner_id", "thread_id", "client_id")}):
                raise db.DBError("duplicate client_id")
        if table == "runs" and row.get("id") and fdb.rows(table, id=row["id"]):
            raise db.DBError("duplicate run")
        return await fdb.insert(table, row)

    monkeypatch.setattr(runs, "_spawn", spawn)
    monkeypatch.setattr(db, "insert", unique_insert)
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
    insert = db.insert
    barriers = {t: asyncio.Barrier(2) for t in ("messages", "runs")}

    async def race(table, row):
        if table in barriers:
            await asyncio.wait_for(barriers[table].wait(), timeout=3)
        return await insert(table, row)

    monkeypatch.setattr(db, "insert", race)
    a, b = await asyncio.gather(api.post(URL, json=BODY), api.post(URL, json=BODY))
    assert a.status_code == b.status_code == 200
    assert a.json() == b.json()
    assert len(fdb.rows("messages")) == len(fdb.rows("runs")) == len(spawned) == 1


@pytest.mark.parametrize("failure", ["before_run", "before_link"])
async def test_partial_send_recovery(api, sends, monkeypatch, failure):
    fdb, spawned = sends
    insert = db.insert

    async def fail_insert(table, row):
        if table == "runs":
            raise db.DBError("run insert failed")
        return await insert(table, row)

    async def fail_update(table, match, values):
        raise db.DBError("message link failed")

    with monkeypatch.context() as patch:
        if failure == "before_run":
            patch.setattr(db, "insert", fail_insert)
        else:
            patch.setattr(db, "update", fail_update)
        assert (await api.post(URL, json=BODY)).status_code == 502
    replay = await api.post(URL, json=BODY)
    assert replay.status_code == 200
    assert len(fdb.rows("messages")) == len(fdb.rows("runs")) == len(spawned) == 1
    assert fdb.rows("messages")[0]["run_id"] == replay.json()["run_id"] == spawned[0]
