"""Single-user tasks and small Vault files, backed up in the same SQLite snapshot as chats."""
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from tubelight_orbit import Tasks

from .file_store import FileStore

LIMIT = 16 * 1024 * 1024


class Task(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class State(BaseModel):
    done: bool


def register(router: APIRouter, connect, path):
    store = FileStore(path)
    with connect() as db:
        Tasks(db).migrate()
        store.migrate(db)

    @router.get("/tasks")
    def tasks():
        with connect() as db:
            return Tasks(db).list()

    @router.post("/tasks")
    def create_task(body: Task):
        with connect() as db:
            try:
                return {"id": Tasks(db).add(body.text)}
            except ValueError as exc:
                raise HTTPException(422, "Enter a task") from exc

    @router.patch("/tasks/{key}")
    def change_task(key: str, body: State):
        with connect() as db:
            try:
                Tasks(db).set_done(key, body.done)
            except KeyError as exc:
                raise HTTPException(404, "Unknown task") from exc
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
