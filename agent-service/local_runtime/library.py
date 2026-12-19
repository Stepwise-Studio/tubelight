"""Single-user tasks and small Vault files, backed up in the same SQLite snapshot as chats."""
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .file_store import FileStore

LIMIT = 16 * 1024 * 1024


class Task(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class State(BaseModel):
    done: bool


def register(router: APIRouter, connect, path):
    store = FileStore(path)
    with connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0)")
        store.migrate(db)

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
            return [dict(r) for r in db.execute("SELECT id,name,size FROM files ORDER BY rowid DESC")]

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
            digest = store.publish(key, data)
            try:
                with connect() as db:
                    db.execute("INSERT INTO files VALUES (?,?,?,?)", (key, name, len(data), digest))
            except Exception:
                store.path(key).unlink(missing_ok=True)
                raise
        from asyncio import to_thread
        await to_thread(write)
        return {"id": key}

    @router.get("/files/{key}")
    def download(key: str):
        with connect() as db:
            row = db.execute("SELECT size,digest FROM files WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "Unknown file")
        try:
            data = store.read(key, *row)
        except (OSError, ValueError):
            raise HTTPException(503, "Vault file missing or damaged. Restore from backup.") from None
        return Response(data, media_type="application/octet-stream", headers={"Content-Disposition": "attachment"})

    @router.delete("/files/{key}")
    def remove(key: str):
        with connect() as db:
            if not db.execute("DELETE FROM files WHERE id=?", (key,)).rowcount:
                raise HTTPException(404, "Unknown file")
        store.path(key).unlink(missing_ok=True)
        return {"id": key}
