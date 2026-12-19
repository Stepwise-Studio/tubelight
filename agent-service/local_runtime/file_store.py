"""Immutable per-file bytes beside SQLite. Portable snapshots embed their bytes."""
from pathlib import Path
from tubelight_storage import object_path, publish, read_verified
from uuid import UUID

INLINE = "CREATE TABLE files(id TEXT PRIMARY KEY, name TEXT NOT NULL, content BLOB NOT NULL)"


class FileStore:
    def __init__(self, database: Path):
        self.root = database.with_name(database.name + ".files")

    def path(self, key: str) -> Path:
        if str(UUID(key)) != key:
            raise ValueError("Invalid Vault file ID")
        return object_path(self.root, key)

    def read(self, key, size, digest):
        return read_verified(self.path(key), size, digest)

    def publish(self, key, data):
        path = self.path(key)
        self.root.mkdir(mode=0o700, exist_ok=True)
        return publish(path, data, replay=True)

    def migrate(self, db):
        # Keep the original table until every file is durable and verified. DDL
        # and the schema version participate in the caller's SQLite transaction.
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 2:
            if db.execute("SELECT 1 FROM files LIMIT 1").fetchone() and not self.root.is_dir():
                raise FileNotFoundError("The desktop Vault directory is missing")
            return
        if version == 0:
            db.execute(INLINE.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
        db.execute("ALTER TABLE files RENAME TO embedded_files")
        db.execute("CREATE TABLE files(id TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL, digest TEXT NOT NULL)")
        for key, name, data in db.execute("SELECT id,name,content FROM embedded_files ORDER BY rowid"):
            digest = self.publish(key, data)
            self.read(key, len(data), digest)
            db.execute("INSERT INTO files VALUES (?,?,?,?)", (key, name, len(data), digest))
        db.execute("DROP TABLE embedded_files")
        db.execute("PRAGMA user_version=2")

    def embed(self, db):
        db.execute("BEGIN IMMEDIATE")
        db.execute("ALTER TABLE files RENAME TO managed_files")
        db.execute(INLINE)
        for key, name, size, digest in db.execute("SELECT id,name,size,digest FROM managed_files ORDER BY rowid"):
            db.execute("INSERT INTO files VALUES (?,?,?)", (key, name, self.read(key, size, digest)))
        db.execute("DROP TABLE managed_files")
        db.execute("PRAGMA user_version=1")
        db.commit()
