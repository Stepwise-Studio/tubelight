import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest

from local_runtime import create_app
from local_runtime.backup import snapshot
from local_runtime.file_store import FileStore


def legacy(tmp_path):
    source = tmp_path / "source.db"
    create_app(source, "fixture")
    path = tmp_path / "legacy.db"
    snapshot(source, path)
    keys = [str(uuid4()) for _ in range(2)]
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany("INSERT INTO files VALUES (?, 'duplicate.txt', ?)", zip(keys, [b"one", b"two"]))
    return path, keys


def test_interrupted_migration_retries_and_keeps_inline_bytes(tmp_path, monkeypatch):
    path, keys = legacy(tmp_path)
    store = FileStore(path)
    publish = FileStore.publish

    def interrupt(self, key, data):
        if key == keys[1]:
            raise OSError("disk full")
        return publish(self, key, data)

    with monkeypatch.context() as patch:
        patch.setattr(FileStore, "publish", interrupt)
        with pytest.raises(OSError, match="disk full"):
            create_app(path, "fixture")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        assert db.execute("SELECT content FROM files ORDER BY rowid").fetchall() == [(b"one",), (b"two",)]
    create_app(path, "fixture")
    assert [store.path(key).read_bytes() for key in keys] == [b"one", b"two"]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
        assert db.execute("SELECT size FROM files").fetchall() == [(3,), (3,)]


def test_portable_snapshot_rejects_damaged_bytes_and_restores_without_source(tmp_path):
    path, keys = legacy(tmp_path)
    create_app(path, "fixture")
    store = FileStore(path)
    archive = tmp_path / "archive.db"
    snapshot(path, archive)
    store.path(keys[0]).write_bytes(b"bad")
    broken = tmp_path / "broken.db"
    with pytest.raises(ValueError, match="checksum"):
        snapshot(path, broken)
    assert not broken.exists()
    store.root.rename(tmp_path / "disconnected")
    with pytest.raises(FileNotFoundError):
        create_app(path, "fixture")
    restored = tmp_path / "restored.db"
    snapshot(archive, restored)
    create_app(restored, "fixture")
    assert [FileStore(restored).path(key).read_bytes() for key in keys] == [b"one", b"two"]
