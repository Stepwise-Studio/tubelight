"""Isolated desktop persistence experiment. Never opens the application database.

Run with .venv/bin/python -m evals.standalone --rows 10000 --queries 20
Optional TL_TEST_PG points at disposable Postgres with pgvector already installed.
For the graph test add langgraph-checkpoint-sqlite==3.0.3 to the eval environment.
Vector scans use NumPy, not a SQLite extension. All times are wall milliseconds.
"""
import argparse
import json
import os
import sqlite3
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

import numpy as np

MIGRATIONS = (
    """CREATE TABLE messages(id INTEGER PRIMARY KEY, thread TEXT NOT NULL, body TEXT NOT NULL);
       CREATE TABLE jobs(id INTEGER PRIMARY KEY, payload TEXT NOT NULL, due INTEGER NOT NULL,
                         lease_until INTEGER, attempt INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0);""",
    """CREATE TABLE facts(id INTEGER PRIMARY KEY, body TEXT NOT NULL, starts INTEGER NOT NULL,
                         ends INTEGER, embedding BLOB NOT NULL, CHECK(ends IS NULL OR ends > starts));
       CREATE VIRTUAL TABLE words USING fts5(body, content='facts', content_rowid='id');
       CREATE TRIGGER index_fact AFTER INSERT ON facts BEGIN
           INSERT INTO words(rowid, body) VALUES (new.id, new.body);
       END;""",
)


def unit(vector):
    v = np.asarray(vector, dtype="<f4")
    norm = np.linalg.norm(v)
    if v.shape != (384,) or not np.isfinite(norm) or norm == 0:
        raise ValueError("expected a finite nonzero 384-dimensional embedding")
    return v / norm


class Desktop:
    def __init__(self, root: Path):
        self.files = root / "files"
        self.files.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(root / "desktop.sqlite", isolation_level=None)
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise ValueError("newer desktop schema")
            for i in range(version, len(MIGRATIONS)):
                self.db.executescript(f"BEGIN IMMEDIATE;{MIGRATIONS[i]} PRAGMA user_version={i+1}; COMMIT;")
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def append(self, thread, body):
        self.db.execute("INSERT INTO messages(thread,body) VALUES (?,?)", (thread, body))

    def conversation(self, thread):
        return [r[0] for r in self.db.execute("SELECT body FROM messages WHERE thread=? ORDER BY id", (thread,))]

    def enqueue(self, payload, due):
        return self.db.execute("INSERT INTO jobs(payload,due) VALUES (?,?)", (payload, due)).lastrowid

    def claim(self, now, lease=60):
        # Single statement, including across processes. Attempt fences off expired workers.
        return self.db.execute("""UPDATE jobs SET lease_until=?,attempt=attempt+1 WHERE id=(
            SELECT id FROM jobs WHERE done=0 AND due<=? AND (lease_until IS NULL OR lease_until<=?)
            ORDER BY due,id LIMIT 1) RETURNING id,attempt,payload""", (now + lease, now, now)).fetchone()

    def finish(self, job, attempt, now):
        return self.db.execute("""UPDATE jobs SET done=1 WHERE id=? AND attempt=? AND done=0
                                AND lease_until>?""", (job, attempt, now)).rowcount == 1

    def remember(self, rows):
        self.db.execute("BEGIN")
        try:
            self.db.executemany("INSERT INTO facts VALUES (?,?,?,?,?)",
                                ((i, body, start, end, unit(v).tobytes()) for i, body, start, end, v in rows))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def search(self, term, at, k=10):
        return [r[0] for r in self.db.execute("""SELECT id FROM words JOIN facts ON facts.id=words.rowid
            WHERE words MATCH ? AND starts<=? AND (ends IS NULL OR ends>?) ORDER BY rank,id LIMIT ?""",
            ('"' + term.replace('"', '""') + '"', at, at, k))]

    def nearest(self, vector, at, k=10):
        query = unit(vector)
        cursor = self.db.execute("SELECT id,embedding FROM facts WHERE starts<=? AND (ends IS NULL OR ends>?)", (at, at))
        best = []
        while rows := cursor.fetchmany(1024):
            ids, blobs = zip(*rows)
            matrix = np.frombuffer(b"".join(blobs), dtype="<f4").reshape(-1, 384)
            scores = np.einsum("ij,j->i", matrix, query)
            best = sorted(best + list(zip(-scores, ids)))[:k]
        return [i for _, i in best]


def approval_step(root, thread, value):
    """Rebuild a real LangGraph graph and reopen the checkpoint database on every invocation."""
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import interrupt

    from typing import TypedDict

    class ApprovalState(TypedDict, total=False):
        request: str
        approved: bool

    def approve(state):
        return {"approved": interrupt(state["request"])}

    graph = StateGraph(ApprovalState)
    graph.add_node("approve", approve)
    graph.add_edge(START, "approve")
    graph.add_edge("approve", END)
    with SqliteSaver.from_conn_string(str(root / "checkpoints.sqlite")) as saver:
        return graph.compile(checkpointer=saver).invoke(value, {"configurable": {"thread_id": thread}})


class PostgresReference:
    def __init__(self, connection, vectors):
        self.db = connection
        self.db.execute("CREATE TEMP TABLE corpus(id integer PRIMARY KEY, embedding vector(384))")
        with self.db.cursor().copy("COPY pg_temp.corpus FROM STDIN") as copy:
            for i, vector in enumerate(vectors):
                copy.write_row((i, json.dumps(unit(vector).tolist())))

    def nearest(self, query):
        return [r[0] for r in self.db.execute(
            "SELECT id FROM pg_temp.corpus ORDER BY embedding <=> %s::vector,id LIMIT 10",
            (json.dumps(unit(query).tolist()),))]


def benchmark(rows, queries, pg=None):
    rng = np.random.default_rng(42)
    vectors = rng.standard_normal((rows, 384), dtype=np.float32)
    with ExitStack() as stack:
        db = Desktop(Path(stack.enter_context(tempfile.TemporaryDirectory())))
        stack.callback(db.close)
        db.remember((i, f"memory {i}", 0, None, v) for i, v in enumerate(vectors))
        engines = {"sqlite": lambda q: db.nearest(q, 0)}
        if pg:
            import psycopg
            engines["postgres"] = PostgresReference(stack.enter_context(psycopg.connect(pg)), vectors).nearest
        samples = {name: [] for name in engines}
        matches = 0
        for q in rng.standard_normal((queries, 384), dtype=np.float32):
            results = []
            for name, recall in engines.items():
                start = time.perf_counter()
                results.append(recall(q))
                samples[name].append((time.perf_counter() - start) * 1000)
            matches += results[0] == results[-1]
        return {"rows": rows, "queries": queries, "identical_top10": matches if pg else None,
                "milliseconds": {key: dict(zip(("p50", "p95"), np.percentile(v, [50, 95]).round(2).tolist()))
                                 for key, v in samples.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=10000)
    parser.add_argument("--queries", type=int, default=20)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.rows, args.queries, os.getenv("TL_TEST_PG"))))
