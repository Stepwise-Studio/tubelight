import asyncio
from unittest.mock import AsyncMock

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool

from app import connectors, graph
from tests.conftest import ai, plan, project, settle, teammate


async def test_dm_run_posts_message_and_streams(api, env):
    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    fake.script = [ai("Hello from Dev.")]

    r = await api.post(f"/threads/dm:{dev['id']}/messages", json={"text": "hi"})
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    await settle()

    msgs = fdb.rows("messages", sender_type="teammate")
    assert [m["text"] for m in msgs] == ["Hello from Dev."]
    stream_id = msgs[0]["meta"]["stream_id"]
    deltas = [p for _, e, p in fdb.broadcasts if e == "delta"]
    assert deltas and deltas[-1] == {"run_id": run_id, "teammate_id": dev["id"], "stream_id": stream_id, "text": "Hello from Dev."}
    assert ("dm:" + dev["id"], "done", {"run_id": run_id, "teammate_id": dev["id"], "stream_id": stream_id}) in fdb.broadcasts
    assert fdb.rows("runs", id=run_id)[0]["status"] == "done"
    states = [p["state"] for _, e, p in fdb.broadcasts if e == "status"]
    assert states[0] == "thinking" and states[-1] == "idle"
    # the system preamble names the teammate and the date
    assert "You are Dev (@dev)" in fake.calls[0][0].content


async def test_rate_limit_error_posts_human_message(api, env):
    import httpx
    import openai

    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    resp = httpx.Response(429, request=httpx.Request("POST", "https://openrouter.ai"))

    def boom(_):
        raise openai.RateLimitError("Rate limit exceeded: free-models-per-day", response=resp, body=None)

    fake.script = [boom]
    await api.post(f"/threads/dm:{dev['id']}/messages", json={"text": "hi"})
    await settle()
    err = fdb.rows("messages", kind="error")
    assert err[0]["text"] == "Daily free model limit reached. It resets at 00:00 UTC."
    assert fdb.rows("runs")[0]["status"] == "error"


async def test_rejected_tool_call_is_retried_with_a_nudge(api, env):
    import httpx
    import openai

    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")

    def rejected(_):
        raise openai.APIError("Tool call validation failed: attempted to call tool 'COMPOSIO_SEARCH_TOOLS' which was "
                              "not in request.tools", request=httpx.Request("POST", "https://api.groq.com"), body=None)

    fake.script = [rejected, ai("Here you go.")]
    await api.post(f"/threads/dm:{dev['id']}/messages", json={"text": "hi"})
    await settle()
    assert [m["text"] for m in fdb.rows("messages", sender_type="teammate")] == ["Here you go."]
    assert "[Note: your last reply called a tool" in fake.calls[1][-1].content
    assert not fdb.rows("messages", kind="error")


async def test_project_routes_by_mention(api, env):
    fdb, fake = env
    dev, tess = teammate(fdb, "dev", "developer"), teammate(fdb, "tess", "tester")
    p = project(fdb, [dev, tess])
    fake.script = [plan(("tess", "Test it.")), ai("Tess checking in.")]
    await api.post(f"/threads/proj:{p['id']}/messages", json={"text": "@tess test it", "mentions": [tess["id"]]})
    await settle()
    [m] = fdb.rows("messages", sender_type="teammate")
    assert m["teammate_id"] == tess["id"]
    # the director reads the chat with the latest message marked; tags are evidence it weighs, not orders
    assert "LATEST MESSAGE — Akhil: @tess test it" in fake.calls[0][-1].content


async def test_project_routes_by_router_model(api, env):
    fdb, fake = env
    dev, tess = teammate(fdb, "dev", "developer"), teammate(fdb, "tess", "tester")
    p = project(fdb, [dev, tess])
    fake.script = [plan(("tess", "Check whether login works."), read="A testing question for Tess."), ai("On it.")]
    await api.post(f"/threads/proj:{p['id']}/messages", json={"text": "does login still work?"})
    await settle()
    [m] = fdb.rows("messages", sender_type="teammate")
    assert m["teammate_id"] == tess["id"]
    # the speaker gets the shared reading and its own part
    assert "What's happening: A testing question for Tess." in fake.calls[1][0].content
    assert "Your part: Check whether login works." in fake.calls[1][0].content


async def test_router_falls_back_to_first_member(api, env):
    fdb, fake = env
    dev, tess = teammate(fdb, "dev", "developer"), teammate(fdb, "tess", "tester")
    p = project(fdb, [dev, tess])
    fake.script = [ai("no idea"), ai("Dev here.")]
    await api.post(f"/threads/proj:{p['id']}/messages", json={"text": "hmm"})
    await settle()
    assert fdb.rows("messages", sender_type="teammate")[0]["teammate_id"] == dev["id"]


async def test_mentions_pass_the_turn_with_a_cap(api, env):
    fdb, fake = env
    dev, tess = teammate(fdb, "dev", "developer"), teammate(fdb, "tess", "tester")
    p = project(fdb, [dev, tess])

    def ping_pong(messages):
        me = "dev" if "(@dev)" in messages[0].content else "tess"
        return ai(f"Over to you, @{'tess' if me == 'dev' else 'dev'}.")

    fake.script = [ping_pong] * 20
    r = await api.post(f"/threads/proj:{p['id']}/messages", json={"text": "go", "mentions": [dev["id"]]})
    await settle()
    said = fdb.rows("messages", kind="text", sender_type="teammate")
    assert len(said) == 7  # dev's first reply, then at most 6 turns asked for by mention
    assert [m["teammate_id"] for m in said[:3]] == [dev["id"], tess["id"], dev["id"]]
    assert fdb.rows("runs", id=r.json()["run_id"])[0]["status"] == "done"
    # tess sees dev's words as a named message, never dev's tool traffic
    tess_view = next(c for c in fake.calls if "(@tess)" in c[0].content)
    assert any(isinstance(m, HumanMessage) and m.content.startswith("[Dev · developer]: Over to you, @tess") for m in tess_view)
    assert "Dev @mentioned you" in tess_view[0].content
    assert not any(isinstance(m, ToolMessage) for m in tess_view)


async def test_at_all_asks_everyone(api, env):
    fdb, fake = env
    dev, tess = teammate(fdb, "dev", "developer"), teammate(fdb, "tess", "tester")
    p = project(fdb, [dev, tess])
    fake.script = [plan(("dev", "Pick one."), ("tess", "Pick one.")), ai("Dev: tabs."), ai("Tess: spaces.")]
    await api.post(f"/threads/proj:{p['id']}/messages", json={"text": "@all tabs or spaces?"})
    await settle()
    said = fdb.rows("messages", kind="text", sender_type="teammate")
    assert [m["teammate_id"] for m in said] == [dev["id"], tess["id"]]
    # each knows the turn order, so nobody replies to someone who hasn't spoken yet
    dev_sys, tess_sys = fake.calls[1][0].content, fake.calls[2][0].content
    assert "Replying after you: Tess" in dev_sys and "Already replied" not in dev_sys
    assert "Already replied to the latest message: Dev" in tess_sys and "Replying after you" not in tess_sys


async def test_plan_orders_the_round_and_speakers_may_pass(api, env):
    fdb, fake = env
    dev, tess, ivy = teammate(fdb, "dev", "developer"), teammate(fdb, "tess", "tester"), teammate(fdb, "ivy", "email")
    p = project(fdb, [dev, tess, ivy])
    fake.script = [plan(("tess", "Roast Dev."), ("ivy", "Roast Dev."), ("dev", "You're the target: fire back last.")),
                   ai("one"), ai("PASS"), ai("three")]
    await api.post(f"/threads/proj:{p['id']}/messages", json={"text": "I want everyone to roast @dev", "mentions": [dev["id"]]})
    await settle()
    said = fdb.rows("messages", kind="text", sender_type="teammate")
    assert [(m["teammate_id"], m["text"]) for m in said] == [(tess["id"], "one"), (dev["id"], "three")]  # a bare PASS is dropped
    assert "Your part: You're the target: fire back last." in fake.calls[3][0].content


async def test_a_request_for_later_gets_one_confirmation_not_the_action(api, env):
    fdb, fake = env
    dev, tess, sol = teammate(fdb, "dev", "developer"), teammate(fdb, "tess", "tester"), teammate(fdb, "sol", "social")
    p = project(fdb, [dev, tess, sol])
    fake.script = [plan(("tess", "Confirm the roast."), ("dev", "Roast Sol."), ("sol", "Fire back."), when="2099-01-01T18:00"),
                   ai("Set for 6 pm.")]
    await api.post(f"/threads/proj:{p['id']}/messages", json={"text": "@tess get everyone to roast @sol at 6 pm"})
    await settle()
    assert [m["teammate_id"] for m in fdb.rows("messages", sender_type="teammate")] == [tess["id"]]
    assert "set a follow-up with follow_up" in fake.calls[1][0].content


async def test_plan_may_choose_nobody_for_a_short_ack_only(api, env):
    fdb, fake = env
    dev, tess = teammate(fdb, "dev", "developer"), teammate(fdb, "tess", "tester")
    p = project(fdb, [dev, tess])
    fake.script = [plan()]
    r = await api.post(f"/threads/proj:{p['id']}/messages", json={"text": "ok thanks!"})
    await settle()
    assert not fdb.rows("messages", sender_type="teammate")
    assert fdb.rows("runs", id=r.json()["run_id"])[0]["status"] == "done"
    # a real question never goes unanswered: an empty plan falls back to a speaker
    fake.script = [plan(), ai("Dev here.")]
    await api.post(f"/threads/proj:{p['id']}/messages", json={"text": "can someone look at why the deploy failed last night?"})
    await settle()
    assert [m["teammate_id"] for m in fdb.rows("messages", sender_type="teammate")] == [dev["id"]]


def _gmail_tool(sent: list):
    def send(recipient_email: str, subject: str, body: str) -> str:
        sent.append({"recipient_email": recipient_email, "subject": subject, "body": body})
        return "sent"

    return StructuredTool.from_function(send, name="GMAIL_SEND_EMAIL", description="Send an email")


async def _approval_setup(api, env, monkeypatch, final: str):
    fdb, fake = env
    sent: list = []

    async def tools_for(user_id, toolkits):
        return [_gmail_tool(sent)]

    monkeypatch.setattr(connectors, "tools_for", tools_for)
    ivy = teammate(fdb, "ivy", "email", allowed_toolkits=["GMAIL"])
    fake.script = [ai(calls=[("GMAIL_SEND_EMAIL", {"recipient_email": "jane@acme.com", "subject": "Hi", "body": "Hello"})]),
                   ai(final)]
    r = await api.post(f"/threads/dm:{ivy['id']}/messages", json={"text": "email jane"})
    await settle()
    return fdb, fake, sent, r.json()["run_id"]


async def test_act_tool_waits_then_approve_with_edits(api, env, monkeypatch):
    fdb, fake, sent, run_id = await _approval_setup(api, env, monkeypatch, "Sent it.")
    [appr] = fdb.rows("approvals")
    assert appr["title"] == "Send email to jane@acme.com: Hi" and appr["status"] == "pending"
    [card] = fdb.rows("messages", kind="approval")
    assert card["meta"]["approval_id"] == appr["id"] and appr["message_id"] == card["id"]
    assert fdb.rows("runs", id=run_id)[0]["status"] == "waiting_approval"
    assert ("waiting" in [p["state"] for _, e, p in fdb.broadcasts if e == "status"])
    assert sent == []

    edited = {"recipient_email": "jane@acme.com", "subject": "Hi", "body": "Hello Jane"}
    r = await api.post(f"/approvals/{appr['id']}", json={"action": "approve", "args": edited})
    assert r.json() == {"ok": True, "status": "approved"}
    await settle()
    assert sent == [edited]
    assert fdb.rows("messages", kind="text", sender_type="teammate")[0]["text"] == "Sent it."
    assert fdb.rows("runs", id=run_id)[0]["status"] == "done"
    r = await api.post(f"/approvals/{appr['id']}", json={"action": "approve"})
    assert r.status_code == 409


async def test_act_tool_reject_tells_the_model(api, env, monkeypatch):
    fdb, fake, sent, run_id = await _approval_setup(api, env, monkeypatch, "Understood, not sending.")
    [appr] = fdb.rows("approvals")
    await api.post(f"/approvals/{appr['id']}", json={"action": "reject", "note": "wrong person"})
    await settle()
    assert sent == []
    last_tool_msg = [m for m in fake.calls[-1] if isinstance(m, ToolMessage)][-1]
    assert "rejected" in last_tool_msg.content and "wrong person" in last_tool_msg.content
    assert fdb.rows("messages", kind="text", sender_type="teammate")[0]["text"] == "Understood, not sending."
    assert fdb.rows("approvals")[0]["status"] == "rejected"


async def test_new_message_supersedes_pending_approval(api, env, monkeypatch):
    fdb, fake, sent, run_id = await _approval_setup(api, env, monkeypatch, "unused")
    fake.script = [ai("Okay, new topic.")]
    ivy = fdb.rows("teammates")[0]
    await api.post(f"/threads/dm:{ivy['id']}/messages", json={"text": "never mind"})
    await settle()
    assert fdb.rows("approvals")[0]["status"] == "expired"
    assert fdb.rows("runs", id=run_id)[0]["status"] == "cancelled"
    # the dangling tool call got a synthetic result so the provider accepts the history
    assert any(isinstance(m, ToolMessage) and "not completed" in m.content for m in fake.calls[-1])


def test_view_names_other_teammates():
    dev = {"id": "1", "handle": "dev", "name": "Dev", "role": "developer"}
    tess = {"id": "2", "handle": "tess", "name": "Tess", "role": "tester"}
    d = ai("I fixed it.")
    d.name = "dev"
    view = graph.view_for(tess, [HumanMessage("fix login"), d], [dev, tess])
    assert view[1].content == "[Dev · developer]: I fixed it." and isinstance(view[1], HumanMessage)
    assert graph.view_for(dev, [HumanMessage("x"), d], [dev, tess])[1] is d


async def test_ask_user_pauses_and_answer_resumes(api, env):
    fdb, fake = env
    sol = teammate(fdb, "sol", "social")
    fake.script = [ai(calls=[("ask_user", {"question": "Which tone?", "options": ["Playful", "Formal"]})]),
                   ai("Going playful.")]
    r = await api.post(f"/threads/dm:{sol['id']}/messages", json={"text": "draft a launch post"})
    await settle()
    [q] = fdb.rows("approvals", kind="question")
    [card] = fdb.rows("messages", kind="question")
    assert card["meta"]["options"] == ["Playful", "Formal"] and card["meta"]["approval_id"] == q["id"]
    assert fdb.rows("runs", id=r.json()["run_id"])[0]["status"] == "waiting_approval"
    assert (await api.post(f"/approvals/{q['id']}", json={"action": "approve"})).status_code == 400

    r = await api.post(f"/approvals/{q['id']}", json={"action": "answer", "answer": "Playful"})
    assert r.json()["status"] == "approved"
    await settle()
    assert [m["text"] for m in fdb.rows("messages", sender_type="user")] == ["draft a launch post", "Playful"]
    tool_msg = [m for m in fake.calls[-1] if isinstance(m, ToolMessage)][-1]
    assert tool_msg.content == "The user answered: Playful"
    assert fdb.rows("messages", kind="text", sender_type="teammate")[0]["text"] == "Going playful."


async def test_reply_to_quotes_the_message(api, env):
    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    fake.script = [ai("First."), ai("Second.")]
    await api.post(f"/threads/dm:{dev['id']}/messages", json={"text": "hi"})
    await settle()
    first = fdb.rows("messages", kind="text", sender_type="teammate")[0]
    await api.post(f"/threads/dm:{dev['id']}/messages", json={"text": "why?", "reply_to": first["id"]})
    await settle()
    human = [m for m in fake.calls[-1] if isinstance(m, HumanMessage)][-1]
    assert human.content.startswith('[Replying to Dev\'s message: "First."]') and human.content.endswith("why?")


async def test_mentioned_app_is_lent_for_the_request_through_approval(api, env, monkeypatch):
    fdb, fake = env
    sent: list = []
    asked: list = []

    async def tools_for(user_id, toolkits):
        asked.append(list(toolkits))
        return [_gmail_tool(sent)] if "GMAIL" in toolkits else []

    async def resolve(name):
        return {"gmail": "GMAIL", "notion": "NOTION"}.get(name.lower())

    async def ready(user_id):
        return {"GMAIL"}  # Notion isn't connected: dropped

    monkeypatch.setattr(connectors, "tools_for", tools_for)
    monkeypatch.setattr(connectors, "resolve", resolve)
    monkeypatch.setattr(connectors, "ready", ready)
    ivy = teammate(fdb, "ivy", "email")  # Gmail isn't one of Ivy's apps
    fake.script = [ai(calls=[("GMAIL_SEND_EMAIL", {"recipient_email": "jane@acme.com", "subject": "Hi", "body": "Hello"})]),
                   ai("Sent it.")]
    r = await api.post(f"/threads/dm:{ivy['id']}/messages", json={"text": "@gmail email jane", "apps": ["gmail", "notion"]})
    await settle()
    assert fdb.rows("messages", sender_type="user")[0]["meta"]["apps"] == ["GMAIL"]
    assert asked[0] == ["GMAIL"] and "@mentioned Gmail in this request" in fake.calls[0][0].content
    [appr] = fdb.rows("approvals")
    # resumed in a fresh run context: the lent app comes back from the saved message, so the call can run
    await api.post(f"/approvals/{appr['id']}", json={"action": "approve"})
    await settle()
    assert sent and fdb.rows("runs", id=r.json()["run_id"])[0]["status"] == "done"
    assert fdb.rows("teammates", id=ivy["id"])[0].get("allowed_toolkits") in (None, [])  # lent, not granted


async def test_a_reply_cut_off_mid_stream_is_retried_not_saved(api, env):
    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    cut = ai("Follow-up set for 1:1")
    cut.response_metadata = {"finish_reason": None}
    fake.script = [cut, ai("Follow-up set for 1:12 PM.")]
    await api.post(f"/threads/dm:{dev['id']}/messages", json={"text": "remind me at 1:12"})
    await settle()
    assert [m["text"] for m in fdb.rows("messages", sender_type="teammate")] == ["Follow-up set for 1:12 PM."]


async def test_signin_card_pauses_until_they_sign_in(api, env, monkeypatch):
    """A site that needs them signed in: a Sign in card (never a password in chat); signed in, the teammate goes on."""
    from app import browser
    fdb, fake = env
    sol = teammate(fdb, "sol", "social")
    opened: list = []

    async def open_signin(owner, tab, label, site, url=""):
        opened.append((tab, label, site))

    monkeypatch.setattr(browser, "open_signin", open_signin)
    fake.script = [ai(calls=[("browser_signin", {"site": "https://www.x.com/home", "reason": "to post for you"})]),
                   ai("You're in. Posting now.")]
    r = await api.post(f"/threads/dm:{sol['id']}/messages", json={"text": "log in to my x account"})
    await settle()
    [card] = fdb.rows("approvals", kind="signin")
    assert card["title"] == "Sign in to x.com" and card["draft"]["tab"] == sol["id"] and opened == [(sol["id"], "Sol", "x.com")]
    assert fdb.rows("messages", kind="signin")[0]["meta"]["approval_id"] == card["id"]
    assert fdb.rows("runs", id=r.json()["run_id"])[0]["status"] == "waiting_approval"
    assert (await api.post(f"/approvals/{card['id']}", json={"action": "approve"})).status_code == 400
    assert (await api.post(f"/approvals/{card['id']}", json={"action": "signed_in"})).json()["status"] == "approved"
    await settle()
    tool_msg = [m for m in fake.calls[-1] if isinstance(m, ToolMessage)][-1]
    assert tool_msg.content.startswith("They signed in to x.com")


async def test_a_question_written_as_json_becomes_a_card(api, env):
    fdb, fake = env
    sol = teammate(fdb, "sol", "social")
    fake.script = [ai('{"question": "How should I log in?", "options": ["You sign in", "Cancel"], "allow_other": false}Pick one.')]
    await api.post(f"/threads/dm:{sol['id']}/messages", json={"text": "log in to x"})
    await settle()
    [q] = fdb.rows("approvals", kind="question")
    assert q["draft"]["options"] == ["You sign in", "Cancel"]
    assert not [m for m in fdb.rows("messages", sender_type="teammate", kind="text") if "{" in (m["text"] or "")]


async def test_ask_teammate_hands_work_over_and_brings_the_answer_back(api, env, monkeypatch):
    from app import tools
    monkeypatch.setattr(tools, "DELEGATE_WAIT_S", 10)
    fdb, fake = env
    chief = teammate(fdb, "max", "Chief of staff")
    dev = teammate(fdb, "dev", "developer")
    fake.script = [ai(calls=[("ask_teammate", {"handle": "@dev", "request": "Is the build green?"})]),
                   ai("Yes, all green."), lambda m: ai("Dev says: " + m[-1].content.split("\n", 1)[1])]
    await api.post(f"/threads/dm:{chief['id']}/messages", json={"text": "ask dev about the build"})
    await settle()
    for _ in range(40):
        if fdb.rows("messages", thread_id=f"dm:{chief['id']}", sender_type="teammate"):
            break
        await asyncio.sleep(0.25)
    assert [m["text"] for m in fdb.rows("messages", thread_id=f"dm:{dev['id']}")] == ["Is the build green?", "Yes, all green."]
    assert fdb.rows("messages", thread_id=f"dm:{chief['id']}", sender_type="teammate")[-1]["text"] == "Dev says: Yes, all green."


async def test_a_teammate_starts_a_named_chat(api, env):
    fdb, fake = env
    mira = teammate(fdb, "mira", "IITM study partner")
    fake.script = [ai(calls=[("new_chat", {"title": "Maths 2", "first_message": "Our Maths 2 chat."})]),
                   ai(calls=[("new_chat", {"title": "maths 2"})]), ai("Done.")]
    await api.post(f"/threads/dm:{mira['id']}/messages", json={"text": "make a chat for maths 2"})
    await settle()
    made = [t for t in fdb.rows("threads", teammate_id=mira["id"]) if t.get("title")]
    assert [t["title"] for t in made] == ["Maths 2"]
    assert fdb.rows("messages", thread_id=made[0]["id"])[0]["text"] == "Our Maths 2 chat."
    assert "already a chat" in fake.calls[-1][-1].content


async def test_a_memory_outage_never_stops_a_reply(api, env, monkeypatch):
    import httpx

    from app import memory
    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")

    async def rate_limited(*_a, **_k):  # 2026-10-27: Cloudflare embeddings answered 429 and three runs died
        raise httpx.HTTPStatusError("429 Too Many Requests", request=httpx.Request("POST", "https://cf"),
                                    response=httpx.Response(429))
    monkeypatch.setattr(memory, "search", rate_limited)
    fake.script = [ai("Checked your inbox.")]
    await api.post(f"/threads/dm:{dev['id']}/messages", json={"text": "check my inbox"})
    await settle()
    assert [m["text"] for m in fdb.rows("messages", sender_type="teammate")] == ["Checked your inbox."]
    assert fdb.rows("runs")[0]["status"] == "done"
    assert any(a.get("name") == "memory_unavailable" for a in fdb.rows("activity"))


async def test_retry_under_an_automation_error_never_replays_an_old_message(api, env):
    fdb, _ = env
    dev = teammate(fdb, "dev", "developer")
    t = f"dm:{dev['id']}"
    old = await fdb.insert("messages", {"thread_id": t, "owner_id": dev["owner_id"], "sender_type": "user", "kind": "text",
                                        "text": "mark that invoice email as read", "created_at": "2026-10-26T15:30:00Z"})
    await fdb.insert("messages", {"thread_id": t, "owner_id": dev["owner_id"], "sender_type": "system", "kind": "error",
                                  "text": "Something went wrong", "created_at": "2026-10-27T08:44:20Z",
                                  "meta": {"event_type": "automation:Inbox check"}})
    r = await api.post(f"/messages/{old['id']}/retry")
    assert r.status_code == 409 and "automation" in r.json()["detail"]
    assert fdb.rows("messages", kind="error")  # the automation's error note stays


async def test_a_chat_reply_cut_off_by_a_restart_goes_on_where_it_stopped(env):
    from datetime import UTC, datetime
    from app import memory, runs
    fdb, fake = env
    ivy = teammate(fdb, "ivy", "Inbox")
    thread = f"dm:{ivy['id']}"
    run = await fdb.insert("runs", {"owner_id": ivy["owner_id"], "thread_id": thread, "trigger": "message",
                                    "teammate_id": ivy["id"], "status": "running", "started_at": datetime.now(UTC).isoformat()})
    ctx = await runs.load_ctx(run["id"], ivy["owner_id"], thread, "message", None)
    app = graph.build(ctx, memory.checkpointer)
    await app.aupdate_state({"configurable": {"thread_id": thread}},  # the message was in, Ivy was mid-reply
                            {"run_id": run["id"], "messages": [HumanMessage("read the 15 resumes")], "active": ivy["id"], "queue": []},
                            as_node="router")
    fake.script = [ai("Read all 15: here are the picks.")]
    await runs.sweep_orphans()
    await settle()
    assert [m["text"] for m in fdb.rows("messages", sender_type="teammate")] == ["Read all 15: here are the picks."]
    assert fdb.rows("runs", id=run["id"])[0]["status"] == "done"


async def test_approved_action_is_resumed_after_restart(env, monkeypatch):
    from datetime import UTC, datetime
    from app import runs
    from tests.conftest import OWNER
    fdb, _ = env
    await fdb.insert("runs", {"id": "r", "owner_id": OWNER, "thread_id": "t", "trigger": "message",
                               "status": "waiting_approval"})
    await fdb.insert("approvals", {"id": "a", "owner_id": OWNER, "thread_id": "t", "run_id": "r",
                                   "status": "approved", "tool_name": "send_email", "draft": {},
                                   "resume_action": "approve", "decided_at": datetime.now(UTC).isoformat()})
    resume = AsyncMock()
    monkeypatch.setattr(runs, "resume", resume)

    await runs.sweep_orphans()

    resume.assert_awaited_once()
    assert resume.await_args.args[0]["id"] == "r"
    assert resume.await_args.args[1] == {
        "approval_id": "a", "action": "approve", "args": None, "note": None, "answer": None,
    }


async def test_privileged_approval_is_not_replayed_after_restart(env, monkeypatch):
    from datetime import UTC, datetime
    from app import runs
    from tests.conftest import OWNER
    fdb, _ = env
    await fdb.insert("runs", {"id": "r", "owner_id": OWNER, "thread_id": "t", "trigger": "message",
                               "status": "waiting_approval"})
    await fdb.insert("approvals", {"id": "a", "owner_id": OWNER, "thread_id": "t", "run_id": "r",
                                   "status": "approved", "tool_name": "computer_run", "draft": {"sudo": True},
                                   "resume_action": "approve", "decided_at": datetime.now(UTC).isoformat()})
    resume = AsyncMock()
    monkeypatch.setattr(runs, "resume", resume)

    await runs.sweep_orphans()

    resume.assert_not_awaited()
    card = fdb.rows("approvals", id="a")[0]
    assert card["status"] == "expired" and card["resume_action"] is None
    assert fdb.rows("runs", id="r")[0]["status"] == "error"


async def test_approval_recovery_failure_does_not_abort_other_decisions(env, monkeypatch):
    from datetime import UTC, datetime
    from app import db, runs
    from tests.conftest import OWNER
    fdb, _ = env
    for ident in ("bad", "good"):
        await fdb.insert("runs", {"id": ident, "owner_id": OWNER, "thread_id": "t", "trigger": "message",
                                   "status": "running", "teammate_id": None})
        await fdb.insert("approvals", {"id": ident, "owner_id": OWNER, "thread_id": "t", "run_id": ident,
            "status": "approved", "tool_name": "send_email", "draft": {}, "resume_action": "approve",
            "decided_at": datetime.now(UTC).isoformat()})
    real_one = db.one
    async def one(table, params):
        if table == "runs" and params.get("id") == "eq.bad":
            raise RuntimeError("temporary failure")
        return await real_one(table, params)
    monkeypatch.setattr(db, "one", one)
    resume = AsyncMock()
    monkeypatch.setattr(runs, "resume", resume)
    await runs.sweep_orphans()
    assert resume.await_count == 1 and resume.await_args.args[0]["id"] == "good"
    assert fdb.rows("approvals", id="bad")[0]["resume_action"] == "approve"
    assert fdb.rows("runs", id="bad")[0]["status"] == "running"


async def test_a_run_stopped_inside_an_action_is_not_redone(env):
    from datetime import UTC, datetime
    from app import memory, runs
    fdb, fake = env
    ivy = teammate(fdb, "ivy", "Inbox")
    thread = f"dm:{ivy['id']}"
    run = await fdb.insert("runs", {"owner_id": ivy["owner_id"], "thread_id": thread, "trigger": "message",
                                    "teammate_id": ivy["id"], "status": "running", "started_at": datetime.now(UTC).isoformat()})
    ctx = await runs.load_ctx(run["id"], ivy["owner_id"], thread, "message", None)
    send = ai(calls=[("GMAIL_SEND_EMAIL", {"to": "a@b.c", "body": "hi"})])
    send.name = "ivy"
    await graph.build(ctx, memory.checkpointer).aupdate_state({"configurable": {"thread_id": thread}},
                                                              {"run_id": run["id"], "messages": [HumanMessage("send it"), send], "active": ivy["id"]},
                                                              as_node="gate")
    await runs.sweep_orphans()
    await settle()
    assert fdb.rows("runs", id=run["id"])[0]["error"] == "Interrupted by a server restart." and not fake.calls


async def test_keyed_direct_message_restarts_between_claim_and_spawn(api, env, monkeypatch):
    from app import runs
    fdb, fake = env
    ivy = teammate(fdb, "ivy", "Inbox")
    url = f"/threads/dm:{ivy['id']}/messages"
    body = {"client_id": "restart-before-spawn", "text": "Read this once"}
    with monkeypatch.context() as patch:
        patch.setattr(runs, "_spawn", lambda run_id, coro: coro.close())
        receipt = (await api.post(url, json=body)).json()
    assert fdb.rows("runs")[0]["dispatch_claim"]
    fake.script = [ai("Read it.")]
    await runs.sweep_orphans()
    await settle()
    await runs.sweep_orphans()
    assert (await api.post(url, json=body)).json() == receipt
    assert len(fake.calls) == 1
    assert [m["text"] for m in fdb.rows("messages", sender_type="teammate")] == ["Read it."]
    [run] = fdb.rows("runs")
    assert run["status"] == "done" and run["dispatch_claim"] is None


async def test_keyed_group_restart_at_input_checkpoint(api, env, monkeypatch):
    from app import db, memory, runs
    fdb, fake = env
    dev, tess = teammate(fdb, "dev", "developer"), teammate(fdb, "tess", "tester")
    thread = "proj:" + project(fdb, [dev, tess])["id"]
    update = db.update

    async def interrupted(table, match, values):
        if table == "runs" and values == {"dispatch_claim": None}:
            return []
        return await update(table, match, values)

    with monkeypatch.context() as patch:
        patch.setattr(db, "update", interrupted)
        result = await api.post(f"/threads/{thread}/messages",
                                json={"client_id": "group-restart", "text": "@tess check it", "mentions": [tess["id"]]})
        assert result.status_code == 200
        await settle()
    [run] = fdb.rows("runs")
    assert run["dispatch_claim"] and not fake.calls
    ctx = await runs.load_ctx(run["id"], run["owner_id"], thread, "message")
    app = graph.build(ctx, memory.checkpointer)
    cfg = {"configurable": {"thread_id": thread}}
    checkpoint = await app.aget_state(cfg)
    assert checkpoint.next == ("router",) and checkpoint.values["run_id"] == run["id"]
    fake.script = [plan(("tess", "Check it.")), ai("Checked.")]
    await runs.sweep_orphans()
    await settle()
    assert [m["text"] for m in fdb.rows("messages", sender_type="teammate")] == ["Checked."]
    assert len([m for m in (await app.aget_state(cfg)).values["messages"] if isinstance(m, HumanMessage)]) == 1


async def test_orphan_never_uses_another_runs_checkpoint(env):
    from app import memory, runs
    fdb, fake = env
    ivy = teammate(fdb, "ivy", "Inbox")
    thread = f"dm:{ivy['id']}"
    run = await fdb.insert("runs", {"owner_id": ivy["owner_id"], "thread_id": thread, "trigger": "message",
                                    "teammate_id": ivy["id"], "status": "running"})
    ctx = await runs.load_ctx(run["id"], ivy["owner_id"], thread, "message")
    await graph.build(ctx, memory.checkpointer).aupdate_state(
        {"configurable": {"thread_id": thread}},
        {"run_id": "different", "messages": [HumanMessage("another turn")], "active": ivy["id"]}, as_node="router")
    await runs.sweep_orphans()
    await settle()
    assert not fake.calls and fdb.rows("runs")[0]["status"] == "error"


async def test_cancel_before_first_instruction_survives_restart(env):
    from app import runs
    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    run = await fdb.insert("runs", {"owner_id": dev["owner_id"], "thread_id": "dm:" + dev["id"],
                                    "trigger": "message", "teammate_id": dev["id"],
                                    "status": "running", "dispatch_pending": True})
    await runs.launch(run["id"], run["owner_id"], run["thread_id"], "Never run",
                      teammate_id=dev["id"], message_id=run["id"], claim=True)
    await runs.cancel(run)
    await runs.sweep_orphans()
    await settle()
    [final] = fdb.rows("runs")
    assert final["status"] == "cancelled" and not final["dispatch_claim"] and not fake.calls


async def test_shutdown_during_claim_preserves_message_for_startup(api, env, monkeypatch):
    from app import runs
    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    started = asyncio.Event()

    async def blocked(*args):
        started.set()
        await asyncio.Event().wait()

    with monkeypatch.context() as patch:
        patch.setattr(runs, "load_ctx", blocked)
        response = await api.post(f"/threads/dm:{dev['id']}/messages",
                                  json={"text": "resume me", "client_id": "shutdown"})
        response.raise_for_status()
        await asyncio.wait_for(started.wait(), timeout=3)
        await asyncio.gather(*runs.interrupt_for_shutdown(), return_exceptions=True)
    [run] = fdb.rows("runs")
    assert run["status"] == "running" and run["dispatch_claim"]
    fake.script = [ai("Resumed once.")]
    await runs.sweep_orphans()
    await settle()
    assert len(fake.calls) == 1 and run["status"] == "done"


async def test_shutdown_after_reply_before_checkpoint_does_not_repeat(api, env, monkeypatch):
    from app import db, runs
    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    fake.script = [ai("Already sent.")]
    published = asyncio.Event()
    insert = db.insert

    async def block_after_publish(table, row, *args, **kwargs):
        result = await insert(table, row, *args, **kwargs)
        if table == "messages" and row.get("sender_type") == "teammate":
            published.set()
            await asyncio.Event().wait()
        return result

    with monkeypatch.context() as patch:
        patch.setattr(db, "insert", block_after_publish)
        response = await api.post(f"/threads/dm:{dev['id']}/messages",
                                  json={"text": "reply once", "client_id": "published"})
        response.raise_for_status()
        await asyncio.wait_for(published.wait(), timeout=3)
        await asyncio.gather(*runs.interrupt_for_shutdown(), return_exceptions=True)
    await runs.sweep_orphans()
    await settle()
    assert fdb.rows("runs")[0]["status"] == "error"
    assert len(fake.calls) == 1
    assert [m["text"] for m in fdb.rows("messages", sender_type="teammate")] == ["Already sent."]


async def test_shutdown_tracks_every_resume_for_the_same_run():
    from app import runs
    for _ in range(2):
        runs._spawn("shared-run", asyncio.Event().wait())
    await asyncio.sleep(0)
    active = runs.interrupt_for_shutdown()
    await asyncio.gather(*active, return_exceptions=True)
    assert len(active) == 2 and all(task.cancelled() for task in active)
    assert "shared-run" not in runs.tasks


async def test_recovery_reads_short_pages_before_mutating_queues(env, monkeypatch):
    from app import runs, db
    fdb, _ = env
    for ident in ("c", "b", "a"):
        await fdb.insert("approvals", {"id": ident, "run_id": ident, "resume_action": "answer",
                                       "decided_at": "1" if ident == "c" else "2"})

    async def capped(table, params):
        return await fdb.select(table, {**params, "limit": "1"})

    recovered = AsyncMock()
    monkeypatch.setattr(db, "select", capped)
    monkeypatch.setattr(runs, "_recover_approval", recovered)
    await runs.sweep_orphans()
    assert [call.args[0]["id"] for call in recovered.await_args_list] == ["c", "a", "b"]


async def test_failed_message_lookup_preserves_pending_dispatch_for_next_startup(api, env, monkeypatch):
    import pytest
    from app import db, runs
    fdb, fake = env
    dev = teammate(fdb, "dev", "developer")
    with monkeypatch.context() as patch:
        patch.setattr(runs, "dispatch", AsyncMock())
        response = await api.post(f"/threads/dm:{dev['id']}/messages",
                                  json={"text": "recover", "client_id": "outage"})
        response.raise_for_status()
        patch.setattr(db, "one", AsyncMock(side_effect=db.DBError("offline")))
        with pytest.raises(db.DBError, match="offline"):
            await runs.sweep_orphans()
    [run] = fdb.rows("runs")
    assert run["status"] == "running" and run["dispatch_pending"]
    fake.script = [ai("Recovered.")]
    await runs.sweep_orphans()
    await settle()
    assert len(fake.calls) == 1 and fdb.rows("runs")[0]["status"] == "done"
