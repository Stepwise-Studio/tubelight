from app import db
from tests.conftest import OWNER


async def test_snapshot_and_approvals_are_scoped(api, env, monkeypatch):
    fake, _ = env
    for owner in [OWNER, "another"]:
        await fake.insert("threads", {"owner_id": owner, "id": owner})
        await fake.insert("approvals", {"owner_id": owner, "thread_id": owner, "kind": "approval"})
    calls = []

    async def select(table, params):
        calls.append(table)
        if table == "threads":
            assert params["messages.owner_id"] == "eq." + OWNER
            assert params["messages.limit"] == "1"
            return [{"id": OWNER, "messages": [{"text": "latest"}]}]
        return await fake.select(table, params)

    monkeypatch.setattr(db, "select", select)
    result = (await api.get("/v1/workspace")).json()
    assert result["previews"] == {OWNER: {"text": "latest"}}
    assert result["threads"] == [{"id": OWNER}]
    assert len(calls) == 6
    assert [a["owner_id"] for a in result["approvals"]] == [OWNER]
    assert (await api.get("/v1/threads/another/approvals")).status_code == 404
    assert len((await api.get(f"/v1/threads/{OWNER}/approvals")).json()["approvals"]) == 1
