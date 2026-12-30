"""Run lifecycle: background tasks, per-thread locks, cancel, approval resume."""
import asyncio
import logging
from uuid import uuid4
from weakref import WeakSet, WeakValueDictionary
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from . import instabox, automations, brief, computers, db, files, followups, graph, knowledge, learn, llm, mem, memory, mind, phone, sandbox

log = logging.getLogger(__name__)
tasks: dict[str, set[asyncio.Task]] = {}
_restarting: WeakSet[asyncio.Task] = WeakSet()
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
docker_ok = False  # set at startup
RUN_TIMEOUT_S = 15 * 60  # a run past this is hung, not slow (sandbox commands cap at 10 minutes)


async def load_ctx(run_id: str, owner_id: str, thread_id: str, trigger: str, event_type: str | None = None) -> graph.RunCtx:
    thread = await db.one("threads", {"id": f"eq.{thread_id}", "owner_id": f"eq.{owner_id}"})
    if not thread:
        raise LookupError("This conversation no longer exists.")
    project = None
    if thread["kind"] == "dm":
        members = await db.select("teammates", {"id": f"eq.{thread['teammate_id']}"})
    else:
        project = await db.one("projects", {"id": f"eq.{thread['project_id']}"})
        links = await db.select("project_members", {"project_id": f"eq.{thread['project_id']}", "order": "added_at"})
        ids = [l["teammate_id"] for l in links]
        rows = {t["id"]: t for t in await db.select("teammates", {"id": f"in.({','.join(ids)})"})} if ids else {}
        members = [rows[i] for i in ids if i in rows]
    if not members:
        raise LookupError("Add a teammate to this project first.")
    profile = await db.one("profiles", {"id": f"eq.{owner_id}"})
    return graph.RunCtx(
        run_id=run_id, owner_id=owner_id, thread_id=thread_id, members=members, project=project,
        user_name=(profile or {}).get("display_name") or "the user", trigger=trigger, event_type=event_type,
        timezone=await db.user_timezone(owner_id) or "UTC",
        brief=await brief.get(thread_id),
        docker=docker_ok,
        computer=await computers.for_run(owner_id),
        project_computer=await computers.for_project(owner_id, project['id']) if project else None,
        phone_notes=await phone.has_notes(owner_id),
        phone_mate=await phone.mate(owner_id),
        kb=await _knowledge(owner_id, members),
        crew=await db.select("teammates", {"owner_id": f"eq.{owner_id}", "select": "id,name,handle,role", "order": "created_at"}),
    )


async def _knowledge(owner_id: str, members: list[dict]) -> dict[str, list[str]]:
    """Each member's knowledge base (file names), read in the background when its files changed."""
    out = {}
    for m in members:
        st = await knowledge.state(m["id"])
        if st["links"]:
            if await knowledge.stale(owner_id, m["id"], st):
                knowledge.sync_later(owner_id, m["id"])
            out[m["id"]] = [f["name"] for f in st["files"].values()]
    return out


async def quoted(thread_id: str, reply_to: str | None) -> str:
    """What the teammate sees when the user swipes to reply: the quoted message ahead of the text."""
    if not reply_to:
        return ""
    q = await db.one("messages", {"id": f"eq.{reply_to}", "thread_id": f"eq.{thread_id}"})
    if not q:
        return ""
    who = "their own earlier message" if q["sender_type"] == "user" else "a teammate's message"
    if q.get("teammate_id"):
        tm = await db.one("teammates", {"id": f"eq.{q['teammate_id']}"})
        who = f"{tm['name']}'s message" if tm else who
    snippet = " ".join(q["text"].split())[:400]
    return f'[Replying to {who}: "{snippet}"]\n'


async def dispatch(message: dict, teammate_id: str | None) -> None:
    """Prepare before claiming. Concurrent recovery and delivery share one claim."""
    owner, thread, key = message["owner_id"], message["thread_id"], message["id"]
    meta = message.get("meta") or {}
    prompt = await quoted(thread, message.get("reply_to")) + message["text"]
    prompt += await files.describe(owner, meta.get("attachments", []))
    await launch(key, owner, thread, prompt, mentions=message.get("mentions"),
                 apps=meta.get("apps", []), teammate_id=teammate_id, message_id=key, claim=True)


async def _resumable(run: dict[str, Any]) -> bool:
    """A chat request cut off by a restart in the last 15 minutes, stopped while a teammate was thinking or reading:
    safe to go on from its last checkpoint. Never one stopped inside an action (it could happen twice)."""
    started = datetime.fromisoformat(run["started_at"]) if run.get("started_at") else None
    if run["trigger"] not in ("message", "schedule", "event") or not started or datetime.now(UTC) - started > timedelta(minutes=15):
        return False
    ctx = await load_ctx(run["id"], run["owner_id"], run["thread_id"], run["trigger"], None)
    state = await graph.build(ctx, memory.checkpointer).aget_state({"configurable": {"thread_id": run["thread_id"]}})
    if state.values.get("run_id") != run["id"] or not state.next or state.interrupts:
        return False
    if run["trigger"] != "message":
        # A scheduled action can have external effects. Only resume at the
        # initial input checkpoint, never from an ambiguous tool invocation.
        messages = state.values.get("messages") or []
        if (tuple(state.next) != ("router",) or not messages or
                messages[-1].id != f"automation:{run['id']}"):
            return False
        from . import events
        event = await db.one("events", {"id": f"eq.{run['id']}", "owner_id": f"eq.{run['owner_id']}"})
        if not event or not event.get("rule_id"):
            return False
        rule = await db.one("event_rules", {"id": f"eq.{event['rule_id']}", "owner_id": f"eq.{run['owner_id']}",
                                            "enabled": "eq.true"})
        if not rule or events._revision(rule) != event["payload"].get("_tl_revision"):
            return False
        run["event_type"] = f"automation:{rule['name']}"
    # A crash between publishing a reply and saving its graph node must never
    # replay that node. Each completed reply carries the same ID in both stores.
    replies = await db.select("messages", {
        "owner_id": f"eq.{run['owner_id']}", "thread_id": f"eq.{run['thread_id']}",
        "run_id": f"eq.{run['id']}", "sender_type": "eq.teammate", "kind": "eq.text", "select": "meta",
    })
    saved = {m.response_metadata.get("tubelight_stream_id") for m in state.values.get("messages", [])
             if isinstance(m, AIMessage)}
    saved.discard(None)
    if any((row.get("meta") or {}).get("stream_id") not in saved for row in replies):
        return False
    if {"tools", "wait"} & set(state.next):
        last = next((m for m in reversed(state.values.get("messages") or []) if isinstance(m, AIMessage)), None)
        return bool(last and last.tool_calls) and all(
            graph.T.classify_call(tc["name"], tc["args"]) == "read" for tc in last.tool_calls)
    return True


_RECOVERY_PAGE = 200
_STORAGE_ERRORS = (db.DBError, httpx.TransportError, psycopg.OperationalError)


async def _recovery_rows(table: str, filters: dict[str, str], timestamp: str) -> list[dict[str, Any]]:
    """Read both queues before mutating either. PostgREST can cap even an explicit limit."""
    rows = []
    params = {**filters, "order": "id.asc", "limit": str(_RECOVERY_PAGE)}
    while page := await db.select(table, params):
        if rows and page[0]["id"] <= rows[-1]["id"]:
            raise db.DBError("Recovery cursor did not advance")
        rows.extend(page)
        params["id"] = f"gt.{page[-1]['id']}"
    rows.sort(key=lambda row: (row.get(timestamp) or "", row["id"]))
    return rows


async def sweep_orphans() -> None:
    """Runs still marked running at startup died with the previous process. A recent chat request goes on where it
    stopped (two of Ivy's replies died in deploys, 2026-10-29); the rest are closed out."""
    orphaned = await _recovery_rows("runs", {"status": "eq.running"}, "started_at")
    queued = await _recovery_rows("approvals", {"resume_action": "not.is.null"}, "decided_at")
    recovering = set()
    for card in queued:
        recovering.add(card["run_id"])
        try:
            await _recover_approval(card)
        except _STORAGE_ERRORS:
            raise  # Fail startup so the next owner can retry the durable decision.
        except Exception:
            # Keep the durable decision queued for the next restart; never let
            # orphan recovery execute or close this run after a failed check.
            log.exception("could not recover approval %s", card.get("id"))
    for run in orphaned:
        if run["id"] in recovering or run["id"] in tasks:
            continue
        try:
            # Only the startup owner reopens a claim. A worker that already
            # crossed the checkpoint boundary no longer matches this token.
            if token := run.get("dispatch_claim"):
                if not await db.update("runs", {
                    "id": f"eq.{run['id']}", "owner_id": f"eq.{run['owner_id']}",
                    "thread_id": f"eq.{run['thread_id']}", "status": "eq.running",
                    "dispatch_claim": f"eq.{token}",
                }, {"dispatch_pending": True, "dispatch_claim": None}):
                    continue
                run["dispatch_pending"] = True
            if run.get("dispatch_pending"):
                started = datetime.fromisoformat(run["started_at"])
                if run["trigger"] in ("schedule", "event") and datetime.now(UTC) - started <= timedelta(minutes=15):
                    from . import events
                    event = await db.one("events", {"id": f"eq.{run['id']}", "owner_id": f"eq.{run['owner_id']}"})
                    if event and await events.recover_event(event, run):
                        continue
                if run["trigger"] == "message" and datetime.now(UTC) - started <= timedelta(minutes=15):
                    message = await db.one("messages", {"id": f"eq.{run['id']}", "run_id": f"eq.{run['id']}",
                        "owner_id": f"eq.{run['owner_id']}", "thread_id": f"eq.{run['thread_id']}",
                        "sender_type": "eq.user"})
                    if message:
                        await dispatch(message, run["teammate_id"])
                        continue
            elif await _resumable(run):
                log.info("resuming run %s after a restart", run["id"])
                _spawn(run["id"], _execute(run["id"], run["owner_id"], run["thread_id"], run["trigger"], None, run.get("event_type")))
                continue
        except _STORAGE_ERRORS:
            # A failed lookup is not evidence that a message or checkpoint is missing.
            raise
        except Exception:
            log.exception("could not check run %s for resuming", run["id"])
            if run.get("dispatch_claim") and not run.get("dispatch_pending"):
                # An uncertain compare-and-set must not close a different worker's run.
                continue
        await _finish(run["id"], run["owner_id"], run["thread_id"], "error", "Interrupted by a server restart.",
                      teammate_id=run["teammate_id"], pending_only=bool(run.get("dispatch_pending")))


async def _recover_approval(card: dict[str, Any]) -> None:
        run = await db.one("runs", {"id": f"eq.{card['run_id']}", "owner_id": f"eq.{card['owner_id']}",
                                    "thread_id": f"eq.{card['thread_id']}", "status": "in.(running,waiting_approval)"})
        action = card["resume_action"]
        privileged = action == "approve" and card["tool_name"] == "computer_run" and card["draft"].get("sudo")
        stale = datetime.now(UTC) - datetime.fromisoformat(card["decided_at"]) > timedelta(minutes=15)
        if not run or privileged or stale:
            expired = await db.update("approvals", {"id": f"eq.{card['id']}", "resume_action": f"eq.{action}"},
                                      {"status": "expired", "resume_action": None})
            if run and expired:
                await _finish(run["id"], run["owner_id"], run["thread_id"], "error",
                              "Decision expired during restart. Please try again.")
        else:
            await resume(run, {"approval_id": card["id"], "action": action, "args": card.get("final_args"),
                               "note": card.get("note"), "answer": card.get("answer")})


async def start(owner_id: str, thread_id: str, text: str, *, mentions: list[str] | None = None, apps: list[str] | None = None,
                lead: str | None = None,
                trigger: str = "message", teammate_id: str | None = None, event_type: str | None = None,
                sender: str | None = None, message_id: str | None = None, only_apps: list[str] | None = None,
                initial_run_id: str | None = None, automation_id: str | None = None) -> str:
    """Insert a runs row and start the graph in the background. Returns run_id."""
    # For keyed sends the server-generated message UUID doubles as the initial
    # run's primary key. Only its insert winner may spawn the graph. Explicit
    # /retry requests still get a fresh run, even for the same message.
    row = {"owner_id": owner_id, "thread_id": thread_id, "trigger": trigger,
           "teammate_id": teammate_id, "status": "running"}
    if automation_id:
        initial_run_id = automation_id
        row["dispatch_pending"] = True
    if initial_run_id:
        row["id"] = initial_run_id
    try:
        run = await db.insert("runs", row)
    except db.DBError:
        if initial_run_id and await db.one("runs", {"id": f"eq.{initial_run_id}", "owner_id": f"eq.{owner_id}",
                                                    "thread_id": f"eq.{thread_id}"}):
            return initial_run_id
        raise
    await launch(run["id"], owner_id, thread_id, text, mentions=mentions, apps=apps, lead=lead, trigger=trigger,
                 teammate_id=teammate_id, event_type=event_type, sender=sender, message_id=message_id, only_apps=only_apps, claim=bool(automation_id))
    return run["id"]


async def launch(run_id: str, owner_id: str, thread_id: str, text: str, *, mentions: list[str] | None = None,
                 apps: list[str] | None = None, lead: str | None = None, trigger: str = "message",
                 teammate_id: str | None = None, event_type: str | None = None, sender: str | None = None,
                 message_id: str | None = None, only_apps: list[str] | None = None, claim: bool = False) -> None:
    """Launch a run row already committed by an atomic database operation."""
    # A named teammate (a DM, an event, a schedule) answers; in a group, the floor plan decides (floor.py): tags are
    # evidence there, not orders ("everyone roast @dev" is for the whole group).
    queue = [teammate_id] if teammate_id else []
    # With the message's id, a retry replaces the failed attempt's copy in the history instead of adding a second one.
    kw: dict[str, Any] = {"id": f"user:{message_id}"} if message_id else ({"id": f"automation:{run_id}"} if claim else {})
    # apps: lent for this request; lead: who speaks first (a fired follow-up's owner); only_apps: an automation's
    # runs may use just the apps it was given (graph.RunCtx.scope)
    if apps or lead or only_apps is not None:
        kw["additional_kwargs"] = {**({"apps": list(apps)} if apps else {}), **({"lead": lead} if lead else {}),
                                   **({"only_apps": list(only_apps)} if only_apps is not None else {})}
    state = {"run_id": run_id, "messages": [HumanMessage(text, name=sender, **kw) if sender else HumanMessage(text, **kw)],
             "queue": queue, "active": None, "handoffs": 0, "plan": {}, "pending": [], "decisions": {}}
    token = str(uuid4()) if claim else None
    if claim and not await db.update("runs", {
        "id": f"eq.{run_id}", "owner_id": f"eq.{owner_id}", "thread_id": f"eq.{thread_id}",
        "status": "eq.running", "dispatch_pending": "eq.true",
    }, {"dispatch_pending": False, "dispatch_claim": token}):
        return
    _spawn(run_id, _execute(run_id, owner_id, thread_id, trigger, state, event_type, dispatch_claim=token))
    await db.activity(owner_id, "run_start", trigger, run_id=run_id, thread_id=thread_id, teammate_id=teammate_id)


async def resume(run: dict[str, Any], decision: dict[str, Any]) -> None:
    # Claim once before invoking any tool. A consumed decision is never replayed.
    if not await db.update("approvals", {
        "id": f"eq.{decision['approval_id']}", "run_id": f"eq.{run['id']}",
        "owner_id": f"eq.{run['owner_id']}", "thread_id": f"eq.{run['thread_id']}",
        "resume_action": f"eq.{decision['action']}",
    }, {"resume_action": None}):
        return
    _spawn(run["id"], _execute(run["id"], run["owner_id"], run["thread_id"], run["trigger"], Command(resume=decision)))


def interrupt_for_shutdown() -> list[asyncio.Task]:
    """Leave interrupted runs for the startup owner to classify, unlike user cancellation."""
    active = [task for group in tasks.values() for task in group]
    for task in active:
        if not task.cancelling():
            _restarting.add(task)
            task.cancel()
    return active


async def cancel(run: dict[str, Any]) -> None:
    active = list(tasks.get(run["id"], ()))
    for task in active:
        _restarting.discard(task)
        task.cancel()
    if active:
        await asyncio.gather(*active, return_exceptions=True)
        # Cancellation before the coroutine's first instruction skips its handler.
        if all(not task.cancelled() for task in active):
            return
    if run["status"] in ("running", "waiting_approval"):
        await db.update("approvals", {"run_id": f"eq.{run['id']}", "status": "eq.pending"}, {"status": "expired"})
        await _finish(run["id"], run["owner_id"], run["thread_id"], "cancelled")
        await sandbox.cleanup(run["id"])


def _spawn(run_id: str, coro) -> None:
    task = asyncio.create_task(coro)
    # Several cards can be answered while the first resume holds the thread lock.
    group = tasks.setdefault(run_id, set())
    group.add(task)

    def forget(done):
        group.discard(done)
        if not group and tasks.get(run_id) is group:
            tasks.pop(run_id)

    task.add_done_callback(forget)


async def _finish(run_id: str, owner_id: str, thread_id: str, status: str, error: str | None = None,
                  teammate_id: str | None = None, *, pending_only: bool = False) -> None:
    match = {"id": f"eq.{run_id}", "owner_id": f"eq.{owner_id}", "thread_id": f"eq.{thread_id}",
             "status": "in.(running,waiting_approval)"}
    values = {"status": status, "error": error, "ended_at": db.now(),
              "dispatch_pending": False, "dispatch_claim": None}
    if pending_only:
        # Recovery may have lost the claim during prompt preparation.
        match.update(status="eq.running", dispatch_pending="eq.true")
    if not await db.update("runs", match, values):
        return
    await db.activity(owner_id, "run_end", status, run_id=run_id, thread_id=thread_id, teammate_id=teammate_id,
                      status="error" if status == "error" else "ok", output={"error": error} if error else None)
    await db.broadcast(thread_id, "status", {"run_id": run_id, "teammate_id": teammate_id, "state": "idle"})
    await followups.after_run(run_id)


async def _supersede(thread_id: str) -> None:
    """A new message arrived while the thread waited for approval: the old request is void."""
    await db.update("approvals", {"thread_id": f"eq.{thread_id}", "status": "eq.pending"}, {"status": "expired"})
    stale = await db.update("runs", {"thread_id": f"eq.{thread_id}", "status": "eq.waiting_approval"},
                            {"status": "cancelled", "error": "Superseded by a newer message.", "ended_at": db.now()})
    for r in stale:
        await sandbox.cleanup(r["id"])
        await db.broadcast(thread_id, "status", {"run_id": r["id"], "teammate_id": r["teammate_id"], "state": "idle"})


async def _execute(run_id: str, owner_id: str, thread_id: str, trigger: str, graph_input: Any,
                   event_type: str | None = None, *, dispatch_claim: str | None = None) -> None:
    ctx: graph.RunCtx | None = None
    active, paused = None, False
    try:
        async with _locks.setdefault(thread_id, asyncio.Lock()), instabox.run_timeout(RUN_TIMEOUT_S):
            ctx = await load_ctx(run_id, owner_id, thread_id, trigger, event_type)
            app = graph.build(ctx, memory.checkpointer)
            cfg = {"configurable": {"thread_id": thread_id}, "recursion_limit": 100}
            state = await app.aget_state(cfg)
            if graph_input is None and state.values.get("run_id") != run_id:
                await _finish(run_id, owner_id, thread_id, "error", "A newer request replaced this checkpoint.")
                return
            if isinstance(graph_input, Command):
                if not state.interrupts or state.values.get("run_id") != run_id:
                    await db.update("approvals", {"run_id": f"eq.{run_id}", "status": "eq.approved"}, {"status": "expired"})
                    await _finish(run_id, owner_id, thread_id, "cancelled", "This approval was no longer active.")
                    return
            if dispatch_claim:
                match = {"id": f"eq.{run_id}", "owner_id": f"eq.{owner_id}", "thread_id": f"eq.{thread_id}",
                         "status": "eq.running", "dispatch_claim": f"eq.{dispatch_claim}"}
                if not await db.one("runs", match):
                    return
            if state.interrupts and not isinstance(graph_input, Command):
                await _supersede(thread_id)
            if dispatch_claim:
                # Persist only the input before allowing the router or any tool to run.
                await app.ainvoke(graph_input, cfg, interrupt_before=["router"], durability="sync")
                if not await db.update("runs", match, {"dispatch_claim": None}):
                    return
                graph_input = None
            await app.ainvoke(graph_input, cfg, durability="sync")
            state = await app.aget_state(cfg)
            active = state.values.get("active")
            paused = bool(state.interrupts)
            if paused:
                await db.update("runs", {"id": f"eq.{run_id}"}, {"status": "waiting_approval"})
                brief.schedule(owner_id, thread_id, ctx.user_name, ctx.timezone)  # track the plan while it waits
            else:
                await _finish(run_id, owner_id, thread_id, "done", teammate_id=active)
                brief.schedule(owner_id, thread_id, ctx.user_name, ctx.timezone)
                tm = next((m for m in ctx.members if m["id"] == active), None) or (
                    ctx.members[0] if len(ctx.members) == 1 else None)
                try:
                    await mem.log_run(owner_id, thread_id, ctx.user_name, state.values.get("messages") or [],
                                      source="journal" if tm and mind.is_memory(tm) else "chat")
                except Exception:
                    db.failed("memory")
                    log.exception("memory: logging the run failed")
                if tm:
                    learn.schedule(owner_id, ctx.user_name, tm, ctx.project["id"] if ctx.project else None, run_id,
                                   state.values.get("messages") or [], f"{graph.local_now(ctx):%A, %B %d, %Y}")
    except asyncio.CancelledError:
        if asyncio.current_task() in _restarting:
            raise
        await _finish(run_id, owner_id, thread_id, "cancelled", teammate_id=active)
    except Exception as e:
        log.exception("run %s failed", run_id)
        text = str(e) if isinstance(e, LookupError) else "This took too long, so I stopped. Try again." if isinstance(
            e, TimeoutError) else (
            "I stopped because this took too many steps. Try splitting the request into smaller parts."
            if isinstance(e, GraphRecursionError) else llm.human_error(e))
        try:
            await db.insert("messages", {"thread_id": thread_id, "owner_id": owner_id, "sender_type": "system",
                                         "text": text, "kind": "error", "run_id": run_id,
                                         **({"meta": {"event_type": event_type}} if event_type else {})})
            await db.activity(owner_id, "error", type(e).__name__, run_id=run_id, thread_id=thread_id,
                              output={"error": str(e)[:1000]}, status="error")
            await _finish(run_id, owner_id, thread_id, "error", text, teammate_id=active)
            if (event_type or "").startswith("automation:"):
                await automations.after_failure(run_id)  # three in a row: it pauses itself and says so
        except Exception:
            log.exception("could not record failure of run %s", run_id)
    finally:
        for tm_id, box in (ctx.sandboxes.items() if ctx else []):
            diff = await box.close()
            if diff:
                await db.activity(owner_id, "sandbox", "diff", run_id=run_id, thread_id=thread_id,
                                  teammate_id=tm_id, output={"diff": diff})
        if not paused:  # the workdir outlives an approval pause (git_push needs it)
            await sandbox.cleanup(run_id)
