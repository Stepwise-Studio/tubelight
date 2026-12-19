import sqlite3
from contextlib import closing

import pytest

from tubelight_orbit import API_VERSION, Tasks


def test_existing_desktop_database_and_transactions(tmp_path):
    path = tmp_path / "Orbit 日本語.sqlite"
    assert API_VERSION == 1
    with closing(sqlite3.connect(path)) as db, db:
        tasks = Tasks(db)
        tasks.migrate()
        first = tasks.add(" First ")
        second = tasks.add("Second")
        tasks.set_done(second, True)
    with closing(sqlite3.connect(path)) as db:
        tasks = Tasks(db)
        tasks.migrate()
        assert tasks.list() == [dict(id=first, text="First", done=0), dict(id=second, text="Second", done=1)]
        tasks.set_done(second, False)
        assert tasks.list()[0]["id"] == second
        db.rollback()
        assert tasks.list()[-1]["done"] == 1
        with pytest.raises(KeyError):
            tasks.set_done("unknown", True)
        for text in (" ", "x" * 501):
            with pytest.raises(ValueError):
                tasks.add(text)
        with pytest.raises(TypeError):
            tasks.set_done(first, "false")
