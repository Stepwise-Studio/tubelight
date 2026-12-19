"""Local-only tests for the desktop storage experiment."""
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import numpy as np
import pytest

from evals.standalone import Desktop, MIGRATIONS, approval_step, benchmark


def test_upgrade_and_reopen(tmp_path):
    root = tmp_path / "Desktop 朝"
    root.mkdir()
    with closing(sqlite3.connect(root / "desktop.sqlite")) as db:
        db.executescript(MIGRATIONS[0] + "PRAGMA user_version=1; INSERT INTO messages VALUES(1,'a','first');")
    with closing(Desktop(root)) as db:
        db.append("a", "second")
        db.append("b", "private")
        (db.files / "note.txt").write_text("hello")
    with closing(Desktop(root)) as db:
        assert db.conversation("a") == ["first", "second"]
        assert (db.files / "note.txt").read_text() == "hello"
        assert db.db.execute("PRAGMA user_version").fetchone() == (len(MIGRATIONS),)
        db.db.execute("PRAGMA user_version=999")
    with pytest.raises(ValueError, match="newer"):
        Desktop(root)


def test_crash_recovery_and_competing_claims(tmp_path):
    with closing(Desktop(tmp_path)) as db:
        job = db.enqueue("follow up", 10)
        assert db.claim(9) is None
    barrier = Barrier(2)

    def compete(_):
        with closing(Desktop(tmp_path)) as db:
            barrier.wait(timeout=5)
            return db.claim(10)

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(compete, range(2))).count((job, 1, "follow up")) == 1
    with closing(Desktop(tmp_path)) as db:
        assert db.claim(69) is None
        assert db.claim(70) == (job, 2, "follow up")
        assert not db.finish(job, 1, 71)
        assert db.finish(job, 2, 71)
    with closing(Desktop(tmp_path)) as db:
        assert db.claim(500) is None


def test_temporal_text_and_cosine_recall(tmp_path):
    a, b = np.eye(2, 384)
    with closing(Desktop(tmp_path)) as db:
        db.remember([(1, "work London", 0, 5, a), (2, "work Paris", 5, None, a * 2),
                     (3, "home Delhi", 0, None, b)])
    with closing(Desktop(tmp_path)) as db:
        assert db.search("work", 4) == [1]
        assert db.search("work", 5) == [2]
        assert db.nearest(a, 4) == [1, 3]
        assert db.nearest(b, 5) == [3, 2]
        with pytest.raises(ValueError):
            db.remember([(4, "rollback", 1, None, a), (5, "invalid", 1, None, a * 0)])
        assert not db.search("rollback", 5)


def test_graph_resumes_after_reopen(tmp_path):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    from langgraph.types import Command
    paused = approval_step(tmp_path, "one", {"request": "send?"})
    assert paused["__interrupt__"][0].value == "send?"
    assert approval_step(tmp_path, "one", Command(resume=True)) == {"request": "send?", "approved": True}


@pytest.mark.skipif(not os.getenv("TL_TEST_PG"), reason="requires disposable pgvector")
def test_exact_ranking_matches_pgvector():
    result = benchmark(200, 5, os.environ["TL_TEST_PG"])
    assert result["identical_top10"] == 5
