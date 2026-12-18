"""Single-user tasks and small Vault files, backed up in the same SQLite snapshot as chats."""
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

LIMIT = 16 * 1024 * 1024


class Task(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class State(BaseModel):
    done: bool


def register(router: APIRouter, connect):
    with connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, name TEXT NOT NULL, content BLOB NOT NULL);
        """)

    @router.get("/tasks")
    def tasks():
        with connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM tasks ORDER BY done,rowid DESC")]

    @router.post("/tasks")
    def create_task(body: Task):
        text = body.text.strip()
        if not text:
            raise HTTPException(422, "Enter a task")
        key = str(uuid4())
        with connect() as db:
            db.execute("INSERT INTO tasks(id,text) VALUES (?,?)", (key, text))
        return {"id": key}

    @router.patch("/tasks/{key}")
    def change_task(key: str, body: State):
        with connect() as db:
            if not db.execute("UPDATE tasks SET done=? WHERE id=?", (body.done, key)).rowcount:
                raise HTTPException(404, "Unknown task")
        return {"id": key, "done": body.done}

    @router.get("/files")
    def files():
        with connect() as db:
            return [dict(r) for r in db.execute("SELECT id,name,length(content) AS size FROM files ORDER BY rowid DESC")]

    @router.post("/files")
    async def save_file(name: str, request: Request):
        if not name.strip() or len(name) > 255 or any(c in name for c in "/\\\x00"):
            raise HTTPException(422, "Choose a file with a valid name")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > LIMIT:
                raise HTTPException(413, "Choose a file up to 16 MiB")
            data.extend(chunk)
        key = str(uuid4())
        def write():
            with connect() as db:
                db.execute("INSERT INTO files VALUES (?,?,?)", (key, name, data))
        from asyncio import to_thread
        await to_thread(write)
        return {"id": key}

    @router.get("/files/{key}")
    def download(key: str):
        with connect() as db:
            row = db.execute("SELECT content FROM files WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "Unknown file")
        return Response(row[0], media_type="application/octet-stream", headers={"Content-Disposition": "attachment"})

    @router.delete("/files/{key}")
    def remove(key: str):
        with connect() as db:
            if not db.execute("DELETE FROM files WHERE id=?", (key,)).rowcount:
                raise HTTPException(404, "Unknown file")
        return {"id": key}
