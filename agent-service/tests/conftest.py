import re
"""Fakes: an in-memory PostgREST (db.*), a scripted chat model, and in-memory LangGraph memory."""
import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app import connectors, db, llm, memory, runs

OWNER = "00000000-0000-0000-0000-00000000000a"
DEFAULTS = {"approvals": {"status": "pending"}, "events": {"status": "received"}, "runs": {"handoffs": 0},
            "messages": {"kind": "text", "meta": {}, "proactive": False}}


class FakeDB:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {}
        self.broadcasts: list[tuple[str, str, dict]] = []

    @staticmethod
    def _ok(row: dict, key: str, cond: str) -> bool:
        if key in ("select", "order", "limit"):
            return True
        if key in ("or", "and"):
            parts = re.split(r",(?![^()]*\))", cond[1:-1])  # commas outside an in.(...) list
            combine = any if key == "or" else all
            return combine(FakeDB._ok(row, "and", c[3:]) if c.startswith("and(")
                           else FakeDB._ok(row, *c.split(".", 1)) for c in parts)
        op, _, val = cond.partition(".")
        if "->>" in key:
            col, sub = key.split("->>")
            v = (row.get(col) or {}).get(sub)
        else:
            v = row.get(key)
        s = str(v).lower() if isinstance(v, bool) else str(v)
        return {"eq": lambda: s == val, "in": lambda: s in val.strip("()").split(","), "gte": lambda: s >= val,
                "lt": lambda: s < val, "gt": lambda: s > val, "ilike": lambda: val.strip("*").lower() in s.lower(), "neq": lambda: s != val,
                "like": lambda: s.startswith(val.rstrip("*")),  # ponytail: trailing-* prefixes only
                "not": lambda: not FakeDB._ok(row, key, val),
                "is": lambda: v is None if val == "null" else s == val}[op]()

    def rows(self, table: str, **eq: Any) -> list[dict]:
        return [r for r in self.tables.get(table, []) if all(r.get(k) == v for k, v in eq.items())]

    async def select(self, table: str, params: dict[str, str]) -> list[dict]:
        out = [r for r in self.tables.get(table, []) if all(self._ok(r, k, c) for k, c in params.items())]
        for order in reversed(params["order"].split(",")) if "order" in params else ():
            col, _, way = order.partition(".")
            out.sort(key=lambda r: str(r.get(col, "")), reverse=way == "desc")
        return [dict(r) for r in out[: int(params.get("limit", 10**6))]]

    async def one(self, table: str, params: dict[str, str]):
        rows = await self.select(table, params)
        return rows[0] if rows else None

    async def insert(self, table: str, row: dict) -> dict:
        row = {"id": str(uuid.uuid4()), "created_at": datetime.now(UTC).isoformat(), **DEFAULTS.get(table, {}), **row}
        if table == "projects":
            row.setdefault("updated_at", row["created_at"])
        if table == "runs":  # the real table stamps runs with started_at, not created_at
            row.setdefault("started_at", row.pop("created_at"))
        self.tables.setdefault(table, []).append(row)
        return dict(row)

    async def insert_many(self, table: str, rows: list[dict], *, ignore_duplicates: bool = False) -> list[dict]:
        inserted = []
        for row in rows:
            duplicate = table == "project_members" and any(
                existing.get("project_id") == row.get("project_id") and
                existing.get("teammate_id") == row.get("teammate_id") for existing in self.tables.get(table, []))
            if table in ("threads", "events") and "id" in row:
                duplicate = bool(self.rows(table, id=row["id"]))
            if ignore_duplicates and duplicate:
                continue
            inserted.append(await self.insert(table, row))
        return inserted

    async def rpc(self, function: str, args: dict) -> dict:
        if function == "create_workspace_project":
            owner = args["p_owner"]
            if any(not self.rows("teammates", id=member, owner_id=owner) for member in args["p_members"]):
                return None
            project = await self.insert("projects", {"owner_id": owner, **{
                key: args["p_" + key] for key in ("name", "description", "color", "icon")}})
            for member in args["p_members"]:
                await self.insert("project_members", {"owner_id": owner, "project_id": project["id"], "teammate_id": member})
            return project
        if function != "enqueue_message_run":
            raise AssertionError(f"Unexpected RPC: {function}")
        keys = {"owner_id": args["p_owner_id"], "thread_id": args["p_thread_id"],
                "client_id": args["p_client_id"]}
        message = next((r for r in self.tables.get("messages", []) if all(r.get(k) == v for k, v in keys.items())), None)
        created_message = message is None
        if created_message:
            message = await self.insert("messages", {**keys, "sender_type": "user", "text": args["p_text"],
                "mentions": args["p_mentions"] or [], "reply_to": args["p_reply_to"], "meta": args["p_meta"],
                "request_hash": args["p_request_hash"]})
        run = next((r for r in self.tables.get("runs", []) if r.get("id") == message["id"]), None)
        created = run is None
        if created:
            run = await self.insert("runs", {"id": message["id"], "owner_id": args["p_owner_id"],
                "thread_id": args["p_thread_id"], "teammate_id": args["p_teammate_id"],
                "trigger": "message", "status": "running", "dispatch_pending": True})
        stored = next(r for r in self.tables["messages"] if r["id"] == message["id"])
        stored["run_id"] = run["id"]
        message["run_id"] = run["id"]
        return {"message": dict(message), "run_id": run["id"], "created": created}

    async def update(self, table: str, match: dict[str, str], values: dict) -> list[dict]:
        hit = [r for r in self.tables.get(table, []) if all(self._ok(r, k, c) for k, c in match.items())]
        for r in hit:
            r.update(values)
            if table == "approvals" and "resume_action" in values:
                if values["resume_action"] == "answer":
                    await self.insert("messages", {"owner_id": r["owner_id"], "thread_id": r["thread_id"],
                        "sender_type": "user", "text": r["answer"].strip(), "run_id": r["run_id"],
                        "meta": {"answer_to": r["id"]}})
                if values["resume_action"] is None:
                    await self.update("runs", {"id": "eq." + r["run_id"]}, {"status": "running"})
        return [dict(r) for r in hit]

    async def delete(self, table: str, match: dict[str, str]) -> None:
        self.tables[table] = [r for r in self.tables.get(table, []) if not all(self._ok(r, k, c) for k, c in match.items())]

    async def broadcast(self, thread_id: str, event: str, payload: dict) -> None:
        self.broadcasts.append((thread_id, event, payload))


class FakeLLM(BaseChatModel):
    """Pops scripted replies. A script item may be a callable(messages) -> AIMessage."""

    script: list[Any] = []
    calls: list[list[BaseMessage]] = []

    @property
    def _llm_type(self) -> str:
        return "fake"

    def _generate(self, messages, stop=None, run_manager=None, **kw) -> ChatResult:
        self.calls.append(list(messages))
        nxt = self.script.pop(0)
        msg = nxt(messages) if callable(nxt) else nxt
        meta = {"finish_reason": "stop", **msg.response_metadata}  # like a real provider; a test can drop it
        return ChatResult(generations=[ChatGeneration(message=msg.model_copy(update={"response_metadata": meta}))])

    def bind_tools(self, tools, **kw):
        return self


def fake_embed(texts: list[str]) -> list[list[float]]:
    out = []
    for t in texts:
        v = [0.0] * memory.DIMS
        for w in t.lower().split():
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % memory.DIMS] += 1.0
        out.append(v)
    return out


@pytest.fixture
async def env(monkeypatch):
    fdb = FakeDB()
    for name in ("select", "one", "insert", "insert_many", "update", "delete", "broadcast", "rpc"):
        monkeypatch.setattr(db, name, getattr(fdb, name))

    async def no_tz(user_id: str) -> None:
        return None
    monkeypatch.setattr(db, "user_timezone", no_tz)
    from app import learn
    monkeypatch.setattr(learn, "schedule", lambda *a: None)  # tested on its own in test_learn
    from app import brief
    monkeypatch.setattr(brief, "schedule", lambda *a: None)  # tested on its own in test_memory
    fake = FakeLLM(script=[], calls=[])
    monkeypatch.setattr(llm, "chat_model", lambda model=None, tools=None, size=0, json=False, skip=0, must_use_tool=False: fake)
    from app import ground

    async def no_look(*a):  # the look-first judge is tested on its own (test_ground, evals/grounding.py)
        return {"look": False, "what": ""}
    monkeypatch.setattr(ground, "judge", no_look)

    async def fine(*a):
        return {"ok": True, "problems": []}
    monkeypatch.setattr(ground, "check", fine)

    async def ctx_window(model: str) -> int:
        return 32_000

    monkeypatch.setattr(llm, "context_window", ctx_window)
    monkeypatch.setattr(connectors, "tools_for", _no_tools)

    async def nothing_connected(user_id: str) -> set[str]:
        return set()

    async def no_catalog() -> list:
        return []

    monkeypatch.setattr(connectors, "ready", nothing_connected)  # never reach the real Composio from tests
    monkeypatch.setattr(connectors, "catalog", no_catalog)
    monkeypatch.setattr(runs, "docker_ok", False)
    monkeypatch.setattr(memory.config, "SUPABASE_DB_URL", "")
    await memory.init(embed_fn=fake_embed)
    fdb.tables["profiles"] = [{"id": OWNER, "display_name": "Akhil", "webhook_token": "tok123"}]
    return fdb, fake


async def _no_tools(user_id, toolkits):
    return []


def teammate(fdb: FakeDB, handle: str, role: str, **kw) -> dict:
    row = {"id": str(uuid.uuid4()), "owner_id": OWNER, "name": handle.title(), "handle": handle, "role": role,
           "bio": "", "system_prompt": f"You are the {role}.", "model": "fake", "allowed_toolkits": [], **kw}
    fdb.tables.setdefault("teammates", []).append(row)
    fdb.tables.setdefault("threads", []).append(
        {"id": f"dm:{row['id']}", "owner_id": OWNER, "kind": "dm", "teammate_id": row["id"]})
    return row


def project(fdb: FakeDB, members: list[dict], name: str = "Launch") -> dict:
    row = {"id": str(uuid.uuid4()), "owner_id": OWNER, "name": name, "description": "", "repo_url": None}
    fdb.tables.setdefault("projects", []).append(row)
    fdb.tables.setdefault("threads", []).append(
        {"id": f"proj:{row['id']}", "owner_id": OWNER, "kind": "project", "project_id": row["id"]})
    for i, m in enumerate(members):
        fdb.tables.setdefault("project_members", []).append(
            {"project_id": row["id"], "teammate_id": m["id"], "owner_id": OWNER, "added_at": f"2026-01-0{i + 1}"})
    return row


async def settle() -> None:
    while runs.tasks:
        await asyncio.gather(*(task for group in runs.tasks.values() for task in group), return_exceptions=True)


@pytest.fixture
async def api(env):
    from app.auth import current_user
    from app.main import app

    app.dependency_overrides[current_user] = lambda: {"id": OWNER}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


def plan(*speakers: tuple[str, str], read: str = "", when: str = "now") -> AIMessage:
    """The floor director's reply: ordered (handle, part) pairs; `when`: now, YYYY-MM-DDTHH:MM or condition."""
    return AIMessage(json.dumps({"read": read, "when": when, "speakers": [{"handle": h, "part": p} for h, p in speakers]}))


def ai(text: str = "", calls: list[tuple[str, dict]] | None = None) -> AIMessage:
    return AIMessage(text, tool_calls=[{"name": n, "args": a, "id": f"call_{uuid.uuid4().hex[:8]}"} for n, a in calls or []])

