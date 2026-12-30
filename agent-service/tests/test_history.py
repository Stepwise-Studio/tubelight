from uuid import UUID

import pytest

from app import runs
from tests.conftest import OWNER

URL = "/v1/threads/chat/messages"


@pytest.fixture
async def history(env):
    fdb, _ = env
    await fdb.insert("threads", {"id": "chat", "owner_id": OWNER})
    await fdb.insert("threads", {"id": "private", "owner_id": "other"})
    for i in (2, 5, 1, 4, 3, 6, 7):
        await fdb.insert("messages", {"id": str(UUID(int=i)), "owner_id": "other" if i == 7 else OWNER,
                                      "thread_id": "elsewhere" if i == 6 else "chat", "text": str(i),
                                      "created_at": f"2026-01-0{2 if i >= 3 else 1}T12:00:00+00:00"})
    return fdb


async def test_history_pages_keep_ties_and_scope(api, history):
    params = {"limit": 2}
    for expected in (["5", "4"], ["3", "2"], ["1"]):
        response = await api.get(URL, params=params)
        assert response.status_code == 200
        body = response.json()
        assert [m["text"] for m in body["messages"]] == expected
        params["cursor"] = body["next_cursor"]
    assert params["cursor"] is None
    assert (await api.get(URL, params={"limit": 5})).json()["next_cursor"] is None


async def test_history_owner_and_validation(api, history):
    for thread in ("private", "missing"):
        url = f"/v1/threads/{thread}/messages"
        assert (await api.get(url)).status_code == 404
        assert (await api.post(url, json={"text": "hi"})).status_code == 404
    for cursor in ("garbage", "2026-01-01T00:00:00+00:00|bad", "2026-01-01|" + str(UUID(int=1))):
        assert (await api.get(URL, params={"cursor": cursor})).status_code == 400
    for limit in (0, 101):
        assert (await api.get(URL, params={"limit": limit})).status_code == 422


async def test_versioned_post_replays_across_legacy_route(api, history, monkeypatch):
    monkeypatch.setattr(runs, "_spawn", lambda _, coro: coro.close())
    body = {"text": "hi", "client_id": "local-123"}
    sent = await api.post(URL, json=body)
    assert sent.status_code == 200
    assert (await api.post("/threads/chat/messages", json=body)).json() == sent.json()
    assert len(history.rows("runs")) == 1


async def test_history_remains_available_with_all_providers_disabled(api, history, monkeypatch):
    from app import llm
    monkeypatch.setattr(llm, "key", lambda _: "")
    assert not llm.eligible("groq:first")
    response = await api.get(URL)
    assert response.status_code == 200
    assert {m["text"] for m in response.json()["messages"]} == {"1", "2", "3", "4", "5"}
