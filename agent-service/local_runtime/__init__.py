"""Standalone desktop service. No hosted backend, provider SDK or dotenv imports."""
from __future__ import annotations

import hmac
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

PREFIX = "/local/v1"
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS teammates (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
    thread_id TEXT REFERENCES threads(id), teammate_id TEXT REFERENCES teammates(id),
    position INTEGER NOT NULL, PRIMARY KEY(thread_id, teammate_id)
);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES threads(id),
    sender_type TEXT NOT NULL, teammate_id TEXT REFERENCES teammates(id),
    text TEXT NOT NULL, created_at TEXT NOT NULL, client_id TEXT,
    reply_to TEXT REFERENCES messages(id), provider_status TEXT,
    UNIQUE(thread_id,client_id)
);
CREATE INDEX IF NOT EXISTS messages_thread ON messages(thread_id);
CREATE INDEX IF NOT EXISTS messages_reply ON messages(reply_to);
PRAGMA user_version=1;
"""
COLUMNS = "id,thread_id,sender_type,teammate_id,text,created_at,client_id"


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Teammate(Input):
    name: str = Field(min_length=1, max_length=100)
    role: str = Field(default="", max_length=2000)


class Thread(Input):
    title: str = Field(min_length=1, max_length=200)
    kind: Literal["dm", "group"] | None = None
    teammate_ids: list[str] = Field(min_length=1, max_length=16)


class ModelChoice(Input):
    model: str = Field(max_length=256)


class Message(Input):
    text: str = Field(min_length=1, max_length=32000)
    client_id: str | None = Field(default=None, min_length=1, max_length=128)


@contextmanager
def database(path: Path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db
    finally:
        db.close()


def now():
    return datetime.now(UTC).isoformat()


def members(db, thread_id):
    return db.execute("SELECT t.* FROM members m JOIN teammates t ON m.teammate_id=t.id "
                      "WHERE thread_id=? ORDER BY position", (thread_id,)).fetchall()


def receipt(db, message_id):
    row = db.execute(f"SELECT {COLUMNS}, provider_status FROM messages WHERE id=?", (message_id,)).fetchone()
    message = dict(row)
    status = message.pop("provider_status")
    replies = db.execute(f"SELECT {COLUMNS} FROM messages WHERE reply_to=? ORDER BY rowid", (message_id,))
    return {"message": message, "replies": [dict(r) for r in replies], "provider_status": status}


def complete(url, model, key, teammate, history):
    prompt = f"You are {teammate['name']}. {teammate['role']} Respond as yourself in this conversation."
    messages = [{"role": "system", "content": prompt}, *history]
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    with httpx.Client(timeout=httpx.Timeout(180, connect=5), trust_env=False, follow_redirects=False) as client:
        response = client.post(url + "/chat/completions", headers=headers,
                               json={"model": model, "messages": messages, "stream": False})
        response.raise_for_status()
        text = response.json()["choices"][0]["message"]["content"]
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Empty completion")
        return text.strip()


def create_app(db_path: str | Path, token: str) -> FastAPI:
    if not token or not token.isascii() or not token.strip():
        raise ValueError("A local session token is required")
    path = Path(db_path).expanduser().resolve()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    url = os.getenv("TL_LOCAL_MODEL_URL", "").strip().rstrip("/")
    default_model = os.getenv("TL_LOCAL_MODEL", "").strip()
    key = os.getenv("TL_LOCAL_MODEL_KEY", "")
    if not url:
        if key:
            raise ValueError("Configure TL_LOCAL_MODEL_URL before supplying a model key")
        url = "http://127.0.0.1:11434/v1"
    if url:
        target = urlsplit(url)
        if (target.scheme not in {"http", "https"} or target.hostname not in {"127.0.0.1", "::1", "localhost"}
                or target.username is not None or target.query or target.fragment):
            raise ValueError("TL_LOCAL_MODEL_URL must be a loopback API base URL")
    with database(path) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] > 1:
            raise RuntimeError("This database requires a newer version of Tubelight")
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    api = APIRouter(prefix=PREFIX)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
            return JSONResponse({"detail": "Local connections only"}, status_code=403)
        if request.url.hostname not in {"127.0.0.1", "::1", "localhost"}:
            return JSONResponse({"detail": "Invalid local host"}, status_code=403)
        if request.url.path.startswith(PREFIX):
            incoming = request.headers.get("authorization", "").encode()
            if not hmac.compare_digest(incoming, f"Bearer {token}".encode()):
                return JSONResponse({"detail": "Invalid desktop session"}, status_code=401)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.get("/health")
    def health():
        return {"ok": True}

    def selected_model(db):
        saved = db.execute("SELECT value FROM settings WHERE name=?", ("model:" + url,)).fetchone()
        return saved[0] if saved else default_model

    @api.get("/models")
    def models():
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        try:
            with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as client:
                response = client.get(url + "/models", headers=headers)
                response.raise_for_status()
                return sorted({m["id"] for m in response.json()["data"] if isinstance(m["id"], str)})
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise HTTPException(503, "Start your local model server and try again.") from exc

    @api.post("/model")
    def choose_model(choice: ModelChoice):
        if choice.model and choice.model not in models():
            raise HTTPException(422, "Choose an installed model")
        with database(path) as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", ("model:" + url, choice.model))
        return {"model": choice.model or None}

    @api.get("/status")
    def status():
        with database(path) as db:
            return {"model": selected_model(db) or None}

    @api.get("/teammates")
    def teammates():
        with database(path) as db:
            return [dict(r) for r in db.execute("SELECT * FROM teammates ORDER BY rowid")]

    @api.post("/teammates")
    def add_teammate(body: Teammate):
        row = {"id": str(uuid.uuid4()), **body.model_dump()}
        with database(path) as db:
            db.execute("INSERT INTO teammates VALUES (:id,:name,:role)", row)
        return row

    @api.get("/threads")
    def threads():
        with database(path) as db:
            rows = db.execute("SELECT * FROM threads ORDER BY updated_at DESC,rowid DESC")
            return [dict(r, teammate_ids=[m["id"] for m in members(db, r["id"])]) for r in rows]

    @api.post("/threads")
    def add_thread(body: Thread):
        ids = body.teammate_ids
        kind = "dm" if len(ids) == 1 else "group"
        if len(set(ids)) != len(ids) or (body.kind and body.kind != kind):
            raise HTTPException(422, "Choose one teammate for a DM or multiple distinct teammates for a group")
        row = {"id": str(uuid.uuid4()), "title": body.title, "kind": kind, "updated_at": now()}
        with database(path) as db:
            db.execute("INSERT INTO threads VALUES (:id,:title,:kind,:updated_at)", row)
            try:
                db.executemany("INSERT INTO members VALUES (?,?,?)", [(row["id"], t, i) for i, t in enumerate(ids)])
            except sqlite3.IntegrityError as error:
                raise HTTPException(422, "Unknown teammate") from error
        return {**row, "teammate_ids": ids}

    @api.get("/threads/{thread_id}/messages")
    def messages(thread_id: str):
        with database(path) as db:
            if not members(db, thread_id):
                raise HTTPException(404, "Unknown thread")
            rows = db.execute(f"SELECT {COLUMNS} FROM messages WHERE thread_id=? ORDER BY rowid", (thread_id,))
            return [dict(r) for r in rows]

    @api.post("/threads/{thread_id}/messages")
    def send(thread_id: str, body: Message):
        message_id = str(uuid.uuid4())
        stamp = now()
        with database(path) as db:
            db.execute("BEGIN IMMEDIATE")
            crew = members(db, thread_id)
            if not crew:
                raise HTTPException(404, "Unknown thread")
            previous = db.execute("SELECT id,text FROM messages WHERE thread_id=? AND client_id=?",
                                  (thread_id, body.client_id)).fetchone()
            if previous:
                if previous["text"] != body.text:
                    raise HTTPException(409, "Message ID reused with different text")
                return receipt(db, previous["id"])
            # A crash during inference leaves the original message visible and never auto-replays a request.
            model = selected_model(db)
            status = "error" if model else "disabled"
            db.execute("INSERT INTO messages(id,thread_id,sender_type,text,created_at,client_id,provider_status) "
                       "VALUES (?,?,'user',?,?,?,?)", (message_id, thread_id, body.text, stamp, body.client_id, status))
            db.execute("UPDATE threads SET updated_at=? WHERE id=?", (stamp, thread_id))
            if status == "disabled":
                return receipt(db, message_id)
            history = db.execute("SELECT text,teammate_id FROM messages WHERE thread_id=? ORDER BY rowid DESC LIMIT 24",
                                 (thread_id,)).fetchall()

        # One model call per turn. Rotate group speakers unless the user names a member.
        names = {m["id"]: m["name"] for m in crew}
        last = next((r["teammate_id"] for r in history if r["teammate_id"]), None)
        index = next((i + 1 for i, m in enumerate(crew) if m["id"] == last), 0)
        speaker = next((m for m in crew if "@" + m["name"].casefold() in body.text.casefold()), crew[index % len(crew)])
        turns = [{"role": "assistant" if r["teammate_id"] == speaker["id"] else "user",
                  "content": (names[r["teammate_id"]] + ": " if r["teammate_id"] else "") + r["text"]}
                 for r in reversed(history)]
        try:
            reply = complete(url, model, key, speaker, turns)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
            with database(path) as db:
                return receipt(db, message_id)

        stamp = now()
        with database(path) as db:
            db.execute("INSERT INTO messages(id,thread_id,sender_type,teammate_id,text,created_at,reply_to) "
                       "VALUES (?,?,'teammate',?,?,?,?)",
                       (str(uuid.uuid4()), thread_id, speaker["id"], reply, stamp, message_id))
            db.execute("UPDATE messages SET provider_status='ok' WHERE id=?", (message_id,))
            db.execute("UPDATE threads SET updated_at=? WHERE id=?", (stamp, thread_id))
            return receipt(db, message_id)

    from .library import register
    register(api, lambda: database(path))
    app.include_router(api)
    assets = Path(__file__).resolve().parents[1] / "app"
    for name in ("faces", "fonts"):
        app.mount("/" + name, StaticFiles(directory=assets / name))
    web = Path(__file__).parent / "web"
    if web.is_dir():
        app.mount("/", StaticFiles(directory=web, html=True))
    return app
