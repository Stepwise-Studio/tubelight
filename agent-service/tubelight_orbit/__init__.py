"""Orbit v1 task operations. Callers own SQLite connections and transactions."""
from sqlite3 import Connection
from uuid import uuid4

API_VERSION = 1


class Tasks:
    def __init__(self, db: Connection):
        self.db = db

    def migrate(self) -> None:
        self.db.execute("CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0)")

    def list(self) -> list[dict]:
        rows = self.db.execute("SELECT id,text,done FROM tasks ORDER BY done,rowid DESC")
        return [dict(id=key, text=text, done=done) for key, text, done in rows]

    def add(self, text: str) -> str:
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise ValueError("Enter a task of up to 500 characters")
        key = str(uuid4())
        self.db.execute("INSERT INTO tasks(id,text) VALUES (?,?)", (key, text.strip()))
        return key

    def set_done(self, key: str, done: bool) -> None:
        if not isinstance(done, bool):
            raise TypeError("done must be a boolean")
        if not self.db.execute("UPDATE tasks SET done=? WHERE id=?", (done, key)).rowcount:
            raise KeyError(key)
