"""Push notifications: bundled per chat, shaped by the user's choices, with faces, sounds and action categories."""
from app import push
from tests.conftest import OWNER, settle


async def test_replies_in_a_burst_go_out_as_one_and_needs_you_kinds_at_once(env, monkeypatch):
    sent = []

    async def send(owner, msg):
        sent.append(msg)
    monkeypatch.setattr(push, "_send", send)
    monkeypatch.setattr(push, "BUNDLE_S", 0.05)
    tess = {"name": "Tess", "avatar_shape": "face:cap", "color": "#F59E0B"}
    dev = {"name": "Dev", "avatar_shape": "robot", "color": "#3B82F6"}
    await push.notify(OWNER, "Tess in Launch", "First **thing**", "proj:p", teammate=tess)
    await push.notify(OWNER, "Dev in Launch", "Second", "proj:p", teammate=dev)
    await push.notify(OWNER, "Tess in Launch", "Third", "proj:p", teammate=tess)
    await push.notify(OWNER, "Ivy needs your approval", "Send the invoice", "proj:p", kind="approval",
                      teammate={"name": "Ivy"}, approval_id="a1")
    assert len(sent) == 1 and sent[0]["categoryId"] == "approval" and sent[0]["data"]["approval_id"] == "a1"
    await settle()
    import asyncio
    await asyncio.sleep(0.1)
    burst = sent[1]
    assert burst["title"] == "Tess and Dev · Launch" and burst["body"] == "Tess: Third (+2 more)"
    assert burst["tag"] == "proj:p" and burst["categoryId"] == "reply" and burst["channelId"] == "tl-chime"
    assert burst["richContent"]["image"].endswith("/faces/cap.png?c=F59E0B")


async def test_only_when_it_needs_me_and_per_chat_settings(env, monkeypatch):
    sent = []

    async def send(owner, msg):
        sent.append(msg)
    monkeypatch.setattr(push, "_send", send)
    monkeypatch.setattr(push, "BUNDLE_S", 0.01)
    await push.set_prefs(OWNER, mode="needed", sound="drop", chats={"dm:x": "all", "proj:quiet": "off"})
    await push.notify(OWNER, "Tess", "hi", "proj:p")  # a reply: not needed
    await push.notify(OWNER, "Dev asked you", "Which branch?", "proj:p", kind="question", approval_id="q1")
    await push.notify(OWNER, "Ivy", "hello", "dm:x")  # this chat wants everything
    await push.notify(OWNER, "Ivy needs your approval", "x", "proj:quiet", kind="approval", approval_id="a2")  # muted
    import asyncio
    await asyncio.sleep(0.05)
    assert [m["data"].get("kind") for m in sent] == ["question", "reply"]
    assert sent[0]["channelId"] == "tl-drop" and sent[0]["categoryId"] == "question"
    p = await push.set_prefs(OWNER, chats={"dm:x": None})
    assert "dm:x" not in p["chats"] and p["mode"] == "needed"


async def test_preferences_api(api, env):
    r = (await api.patch("/notifications/prefs", json={"mode": "needed", "sound": "bell", "chats": {"proj:a": "off"}})).json()
    assert r["mode"] == "needed" and r["sound"] == "bell" and r["chats"] == {"proj:a": "off"} and "chime" in r["sounds"]
    assert (await api.patch("/notifications/prefs", json={"sound": "foghorn"})).status_code == 400
    assert (await api.get("/notifications/prefs")).json()["sound"] == "bell"


def test_android_gets_a_data_only_message_expo_draws_with_buttons_sound_and_face():
    p = {"mode": "all", "sound": "drop", "chats": {}}
    msg = push._message(p, "Ivy needs your approval", "Send the invoice", {"thread_id": "dm:i", "approval_id": "a1"},
                        "approval", "a1", "https://img/face.png")
    import json
    d = push.fcm_data(msg)
    assert d["title"] == "Ivy needs your approval" and d["message"] == "Send the invoice" and d["categoryId"] == "approval"
    assert d["channelId"] == "tl-drop" and d["tag"] == "a1" and d["image"] == "https://img/face.png"
    assert json.loads(d["body"]) == {"thread_id": "dm:i", "approval_id": "a1", "kind": "approval"}
    assert all(isinstance(v, str) for v in d.values())  # FCM data values must be strings


async def test_fcm_tokens_go_through_firebase_and_expo_tokens_are_the_fallback(env, monkeypatch):
    fdb, _ = env
    from tests.conftest import OWNER
    fdb.tables["push_tokens"] = [{"token": "fcm-1", "platform": "fcm", "owner_id": OWNER},
                                 {"token": "ExponentPushToken[x]", "platform": "android", "owner_id": OWNER}]
    via = []

    async def fake_fcm(sa, tokens, message):
        via.append(("fcm", tokens))
        return ["fcm-1"]  # this one was uninstalled
    monkeypatch.setattr(push, "_send_fcm", fake_fcm)
    monkeypatch.setattr(push, "_service_account", lambda: {"project_id": "p"})
    await push._send(OWNER, {"title": "t", "body": "b", "data": {}, "channelId": "tl-chime", "tag": "x"})
    assert via == [("fcm", ["fcm-1"])] and [r["token"] for r in fdb.tables["push_tokens"]] == ["ExponentPushToken[x]"]


async def test_faces_are_served_from_the_service(api, env):
    r = await api.get("/faces/cap.png", params={"c": "F59E0B;rm -rf"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content.startswith(b"\x89PNG")
    assert push._face_key({"name": "Kai", "avatar_shape": "bot"})[0] in push.FACES  # old seeds still get a face


def test_drawings_read_as_their_title_in_notifications():
    from app import genui
    text = 'Here is your week.\n```openui\nroot = Card("Focus hours", null, [c])\nc = BarChart(["Mon"], [Series("F", [3])])\n```\nNice.'
    assert genui.plain(text) == "Here is your week.\n📊 Focus hours\nNice."
    assert genui.plain("```openui\nroot = Card(null, [c])") == "📊 Chart"  # still streaming, no title
    assert "BarChart(" in genui.PROMPT



async def test_pending_replies_survive_restart_and_respect_new_mute(env, monkeypatch):
    from unittest.mock import AsyncMock
    import asyncio
    send = AsyncMock()
    monkeypatch.setattr(push, "_send", send)
    await push.shutdown()
    await push.notify(OWNER, "Tess", "hello", "dm:a")
    await push.notify(OWNER, "Dev", "quiet", "dm:b")
    await push.shutdown()
    await push.set_prefs(OWNER, chats={"dm:b": "off"})
    monkeypatch.setattr(push, "BUNDLE_S", 0)
    await push.recover()
    await asyncio.gather(*push._tasks)
    send.assert_awaited_once()
    assert send.await_args.args[1]["body"] == "hello"
    assert not await push.memory.store.asearch(push.QUEUE)


async def test_unknown_push_preferences_suppress_delivery(env, monkeypatch):
    from unittest.mock import AsyncMock
    send = AsyncMock()
    monkeypatch.setattr(push, "_send", send)
    monkeypatch.setattr(push, "prefs", AsyncMock(side_effect=RuntimeError))
    await push.notify(OWNER, "Private", "message", "dm:a", kind="approval")
    send.assert_not_awaited()


async def test_transport_failure_retains_pending_reply(env, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from app import db
    await push.shutdown()
    monkeypatch.setattr(push, "BUNDLE_S", 0)
    monkeypatch.setattr(db, "select", AsyncMock(side_effect=db.DBError("offline")))
    await push.notify(OWNER, "Tess", "retry", "dm:recover")
    await asyncio.gather(*push._tasks)
    assert len(await push.memory.store.asearch(push.QUEUE)) == 1


async def test_portable_push_requires_opt_in(api, env, monkeypatch):
    monkeypatch.setenv("TL_RECORD_SOCKET", "/run/records.sock")
    monkeypatch.delenv("TL_PORTABLE_PUSH", raising=False)
    body = {"token": "ExponentPushToken[fixture]", "platform": "android"}
    assert (await api.post("/v1/push/register", json=body)).status_code == 403
    assert (await api.post("/v1/push/remove", json=body)).json() == {"registered": False}
    monkeypatch.setenv("TL_PORTABLE_PUSH", "1")
    assert (await api.post("/v1/push/register", json=body)).json() == {"registered": True}
    assert (await api.post("/v1/push/check", json=body)).json() == {"registered": True}
    assert (await api.post("/v1/push/remove", json=body)).json() == {"registered": False}
    assert (await api.post("/v1/push/check", json=body)).json() == {"registered": False}
