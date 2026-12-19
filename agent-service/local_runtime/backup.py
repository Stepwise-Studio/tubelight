"""Consistent SQLite export and restore to a new file, including recent WAL writes."""
import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .file_store import FileStore


def snapshot(source: Path, target: Path):
    source = source.expanduser().resolve(strict=True)
    target = target.expanduser()
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if any(Path(str(target) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')):
        raise FileExistsError("Destination has SQLite sidecar files")
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as src:
        tables = {row[0] for row in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'teammates', 'threads', 'members', 'messages', 'settings', 'tasks', 'files'} <= tables:
            raise ValueError("Expected a Tubelight desktop database")
        if src.execute('PRAGMA user_version').fetchone()[0] not in (1, 2):
            raise ValueError("Unsupported desktop schema")
        os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        try:
            with closing(sqlite3.connect(target)) as dst:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")
                if dst.execute("PRAGMA user_version").fetchone()[0] == 2:
                    FileStore(source).embed(dst)
                if dst.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or dst.execute('PRAGMA foreign_key_check').fetchone():
                    raise ValueError("Invalid database snapshot")
        except BaseException:
            target.unlink(missing_ok=True)
            raise


def run(args, database):
    parser = argparse.ArgumentParser(description=__doc__)
    choices = parser.add_mutually_exclusive_group(required=True)
    choices.add_argument('--backup', type=Path)
    choices.add_argument('--restore', type=Path)
    options = parser.parse_args(args)
    try:
        if options.backup:
            snapshot(Path(database), options.backup)
        else:
            snapshot(options.restore, Path(database))
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Could not copy the database. {exc}\n")
    print("Backup complete." if options.backup else "Restore complete.")
