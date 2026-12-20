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


async def test_receipts_are_scoped_monotonic_and_capped(api, env):
    fake, _ = env
    first, middle, last, future = [f"2026-12-18T00:00:0{i}+00:00" for i in range(4)]
    for owner in (OWNER, "other"):
        await fake.insert("threads", {"owner_id": owner, "id": owner, "last_read_at": first, "last_message_at": last})
    path = f"/v1/threads/{OWNER}/read"
    assert (await api.put("/v1/threads/other/read", json={"through": last})).status_code == 404
    assert (await api.put(path, json={"through": "2026-12-18T00:00:00"})).status_code == 422
    for at, expected in [(middle, middle), (first, middle), (middle, middle), (future, last)]:
        assert (await api.put(path, json={"through": at})).status_code == 200
        assert fake.rows("threads", id=OWNER)[0]["last_read_at"] == expected
    assert fake.rows("threads", id="other")[0]["last_read_at"] == first


async def test_versioned_project_create_adds_only_owned_members(api, env):
    fake, _ = env
    from tests.conftest import teammate
    own = teammate(fake, "own", "Own")
    other = teammate(fake, "other", "Other", owner_id="another")
    response = await api.post("/v1/projects", json={
        "name": "  Design  ", "description": "  Shared work  ", "color": "#123abc",
        "icon": "group", "teammate_ids": [own["id"]],
    })
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["project"]["name"] == "Design"
    assert result["project"]["description"] == "Shared work"
    assert result["members"] == [{"project_id": result["project"]["id"], "teammate_id": own["id"]}]
    denied = await api.post("/v1/projects", json={"name": "No", "teammate_ids": [other["id"]]})
    assert denied.status_code == 404, denied.text
    assert len(fake.rows("projects")) == 1


async def test_versioned_project_create_rejects_duplicate_and_invalid_fields(api, env):
    fake, _ = env
    from tests.conftest import teammate
    own = teammate(fake, "own", "Own")
    duplicate = await api.post("/v1/projects", json={"name": "Design", "teammate_ids": [own["id"], own["id"]]})
    invalid = await api.post("/v1/projects", json={"name": "   ", "color": "#123456"})
    assert duplicate.status_code == 400
    assert invalid.status_code == 422
    assert not fake.rows("projects")


async def test_project_settings_are_owner_scoped(api, env):
    fake, _ = env
    from tests.conftest import teammate
    own = teammate(fake, "own", "Own")
    other = teammate(fake, "other", "Other", owner_id="another")
    created = await api.post("/v1/projects", json={"name": "Design"})
    project_id = created.json()["project"]["id"]
    patch = await api.patch(f"/v1/projects/{project_id}", json={"name": "  Research  ", "color": "#abcdef"})
    assert patch.status_code == 200, patch.text
    assert patch.json()["name"] == "Research" and patch.json()["color"] == "#abcdef"
    assert (await api.patch(f"/v1/projects/{project_id}", json={})).status_code == 400
    assert (await api.post(f"/v1/projects/{project_id}/members", json={"teammate_ids": [own["id"]]})).status_code == 200
    assert fake.rows("project_members", project_id=project_id, teammate_id=own["id"])
    assert (await api.post(f"/v1/projects/{project_id}/members", json={"teammate_ids": [own["id"]]})).status_code == 200
    assert len(fake.rows("project_members", project_id=project_id, teammate_id=own["id"])) == 1
    denied = await api.post(f"/v1/projects/{project_id}/members", json={"teammate_ids": [other["id"]]})
    assert denied.status_code == 404
    assert (await api.delete(f"/v1/projects/{project_id}/members/{own['id']}")).status_code == 200
    assert not fake.rows("project_members", project_id=project_id)
    foreign = await fake.insert("projects", {"owner_id": "another", "name": "Private", "description": "",
        "color": "#123456", "icon": None, "updated_at": "2026-12-20T00:00:00+00:00"})
    assert (await api.delete(f"/v1/projects/{foreign['id']}")).status_code == 404
    assert (await api.delete(f"/v1/projects/{project_id}")).status_code == 200
    assert fake.rows("projects", id=foreign["id"], owner_id="another")
    assert fake.rows("teammates", id=other["id"], owner_id="another")


async def test_extra_thread_lifecycle_is_owner_scoped(api, env):
    from tests.conftest import teammate
    fake, _ = env
    own = teammate(fake, "own", "Own")
    other = teammate(fake, "other", "Other", owner_id="another")
    created = await api.post("/v1/threads", json={"teammate_id": own["id"], "suffix": "room1"})
    assert created.status_code == 201, created.text
    thread_id = created.json()["id"]
    assert thread_id == f"dm:{own['id']}:room1"
    assert (await api.post("/v1/threads", json={"teammate_id": own["id"], "suffix": "room1"})).json() == created.json()
    assert (await api.post("/v1/threads", json={"teammate_id": other["id"], "suffix": "private"})).status_code == 404
    renamed = await api.patch(f"/v1/threads/{thread_id}", json={"title": "  Research  "})
    assert renamed.status_code == 200 and renamed.json()["title"] == "Research"
    assert (await api.delete(f"/v1/threads/{thread_id}")).status_code == 200
    assert not fake.rows("threads", id=thread_id)
    main = f"/v1/threads/dm:{own['id']}"
    assert (await api.patch(main, json={"title": "Inbox"})).json()["title"] == "Inbox"
    assert (await api.delete(main)).status_code == 404
    assert len(fake.rows("threads", id="dm:" + own["id"])) == 1
