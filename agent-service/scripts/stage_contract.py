"""Isolated real PostgREST exercise. Run python -m scripts.stage_contract with Docker available."""
import asyncio
import os
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import ExitStack
from unittest.mock import patch

import httpx

from scripts.restore_drill import BOOT, IMAGE, OWNERS, ROOT, SEED, docker


async def exercise(base, pg):
    from app import db, events, main, runs
    from app.auth import current_user

    launched = []

    def spawn(run_id, coroutine):
        launched.append(run_id)
        coroutine.close()

    async def gateway(request):
        request.url = request.url.copy_with(path=request.url.path.removeprefix("/rest/v1"))

    async with httpx.AsyncClient(base_url=base, event_hooks={"request": [gateway]}) as rest, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as client:
        with patch.object(db, "_client", rest), patch.object(runs, "_spawn", spawn), patch.dict(
            main.app.dependency_overrides, {current_user: lambda: {"id": OWNERS[0]}}
        ):
            snapshot = await client.get("/v1/workspace")
            assert snapshot.status_code == 200, snapshot.text
            data = snapshot.json()
            assert len(data["threads"]) == len(data["previews"]) == len(data["teammates"]) == 1
            thread = data["threads"][0]["id"]
            assert data["previews"][thread]["text"] == "hello " + OWNERS[0]
            url = f"/v1/threads/{thread}"
            assert len((await client.get(url + "/approvals")).json()["approvals"]) == 1
            foreign = (await rest.get("/rest/v1/threads", params={"owner_id": "eq." + OWNERS[1]})).json()[0]["id"]
            assert (await client.get(f"/v1/threads/{foreign}/approvals")).status_code == 404
            body = {"client_id": "offline-1", "text": "retry"}
            responses = await asyncio.gather(*(client.post(url + "/messages", json=body) for _ in range(10)))
            assert all(r.status_code == 200 for r in responses), [r.text[:200] for r in responses]
            assert len(launched) == 1 and {r.json()["run_id"] for r in responses} == set(launched)
            conflict = await client.post(url + "/messages", json={**body, "text": "changed"})
            assert conflict.status_code == 409 and len(launched) == 1
            first = (await client.get(url + "/messages", params={"limit": 1})).json()
            second = (await client.get(url + "/messages", params={"cursor": first["next_cursor"]})).json()
            assert first["messages"][0]["text"] == "retry"
            assert [m["text"] for m in second["messages"]] == ["hello " + OWNERS[0]]
            receipt = {"through": first["messages"][0]["created_at"]}
            assert (await client.put(f"/v1/threads/{foreign}/read", json=receipt)).status_code == 404
            assert (await client.put(url + "/read", json=receipt)).status_code == 200
            older = {"through": second["messages"][0]["created_at"]}
            assert (await client.put(url + "/read", json=older)).status_code == 200
            updated = (await client.get("/v1/workspace")).json()["threads"][0]
            assert updated["last_read_at"] == receipt["through"], updated
            # Simulate process death after commit but before the dispatch claim.
            with patch.object(runs, "dispatch", return_value=None):
                pending = await client.post(url + "/messages", json={**body, "client_id": "restart-1"})
                pending.raise_for_status()
            record = pending.json()
            key = {"id": f"eq.{record['run_id']}"}
            assert (await db.one("runs", key))["dispatch_pending"]
            await asyncio.gather(*(runs.dispatch(record["message"], None) for _ in range(5)))
            assert launched.count(record["run_id"]) == 1
            assert not (await db.one("runs", key))["dispatch_pending"]
            token = (await db.one("runs", key))["dispatch_claim"]
            assert token
            # Break the lookup after the claim is reopened, then restart recovery.
            def execute(statement):
                docker("exec", pg, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-c", statement)

            execute("revoke select on public.messages from fixture")
            try:
                await runs.sweep_orphans()
            except db.DBError as exc:
                assert "permission denied" in str(exc), exc
            else:
                raise AssertionError("Startup accepted an unreadable message queue")
            finally:
                execute("grant select on public.messages to fixture")
            assert len(launched) == 2
            assert (await db.one("runs", key))["status"] == "running"
            with patch.object(runs, "_RECOVERY_PAGE", 1):
                await runs.sweep_orphans()
            assert all(launched.count(reply.json()["run_id"]) == 2 for reply in (responses[0], pending))
            replacement = (await db.one("runs", key))["dispatch_claim"]
            assert replacement and replacement != token
            assert not await db.update("runs", {**key, "dispatch_claim": "eq." + token},
                                       {"dispatch_claim": None})
            assert (await db.one("runs", key))["dispatch_claim"] == replacement
            rule = await db.insert("event_rules", {"owner_id": OWNERS[0], "name": "Recovery",
                "teammate_id": data["teammates"][0]["id"], "event_type": "schedule", "match": {"tz": "UTC"}})
            occurrences = await asyncio.gather(*(events._occurrence(rule, "schedule", "schedule",
                {"slot": "sample"}, "sample") for _ in range(5)))
            [event] = [item for item in occurrences if item]
            await events.recover_received()
            await events.recover_received()
            assert launched.count(event["id"]) == 1
            assert (await db.one("events", {"id": "eq." + event["id"]}))["run_id"] == event["id"]
            print("PASS concurrent schedule receipts and single recovery")
            print("PASS dispatch recovery and rejection of stale worker claims")
            print("PASS owner isolation, workspace, read receipts, approvals, 10 concurrent sends, 1 run and history cursor")


def main():
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    net = "tl-stage-" + uuid.uuid4().hex[:12]
    with ExitStack() as cleanup:
        docker("network", "create", net)
        cleanup.callback(docker, "network", "rm", net)

        def start(*args):
            container = docker("run", "--rm", "-d", "--network", net, *args).decode().strip()
            cleanup.callback(docker, "rm", "-f", container)
            return container

        root = cleanup.enter_context(tempfile.TemporaryDirectory())
        socket = os.path.join(root, "pg")
        os.mkdir(socket)
        os.chmod(socket, 0o777)  # inside a private 0700 directory
        pg = start("--network-alias", "db", "-v", f"{socket}:/check", "-e", "POSTGRES_PASSWORD=fixture",
                   IMAGE, "-c", "wal_level=logical", "-c", "unix_socket_directories=/var/run/postgresql,/check")
        for _ in range(60):
            if b"accepting connections" in docker("exec", pg, "sh", "-c", "pg_isready -h 127.0.0.1 || true"):
                break
            time.sleep(.5)
        sql = [BOOT, *(p.read_text() for p in sorted((ROOT / "supabase/migrations").glob("*.sql")))]
        sql += [f"insert into auth.users values ('{owner}','fixture@example.invalid','{{}}');" for owner in OWNERS]
        sql += [SEED.split("insert into mem_entities")[0],
                "create role fixture nologin bypassrls; grant select,insert,update on all tables in schema public to fixture;",
                "grant execute on function public.enqueue_message_run(uuid,text,text,text,text,uuid[],uuid,jsonb,uuid) to fixture;",
                "grant execute on function public.create_message_run(uuid,text,text,text,text,uuid[],uuid,jsonb,uuid) to fixture;"]
        docker("exec", "-i", pg, "psql", "-Xq", "-U", "postgres", "-v", "ON_ERROR_STOP=1", data="\n".join(sql).encode())
        rest = start("-p", "127.0.0.1::3000", "-e", "PGRST_DB_URI=postgres://postgres:fixture@db/postgres",
                     "-e", "PGRST_DB_ANON_ROLE=fixture", "postgrest/postgrest:v12.2.12")
        base = "http://" + docker("port", rest, "3000/tcp").decode().strip() + "/rest/v1"
        # PostgREST serves at the root. Strip Supabase's gateway prefix locally.
        for _ in range(60):
            try:
                if httpx.get(base.removesuffix("/rest/v1") + "/threads", timeout=1).is_success:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(.25)
        else:
            raise RuntimeError("Disposable PostgREST did not start")
        asyncio.run(exercise(base.removesuffix("/rest/v1"), pg))
        docker("exec", pg, "createdb", "-U", "postgres", "runtime_budgets")
        subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_llm_budget.py::test_shared_budget_independent_pools"],
                       env={**{k: v for k, v in os.environ.items() if not k.startswith("PG")},
                            "TL_TEST_BUDGET_DB": "1", "PGHOST": socket, "PGUSER": "postgres",
                            "PGDATABASE": "runtime_budgets", "PGPORT": "5432"},
                       cwd=ROOT / "agent-service", check=True)
        docker("exec", pg, "createdb", "-U", "postgres", "runtime_memory")
        docker("exec", pg, "psql", "-U", "postgres", "-d", "runtime_memory", "-v", "ON_ERROR_STOP=1",
               "-c", "CREATE EXTENSION vector")
        subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_mem.py", "tests/test_mind.py",
                        "tests/test_standalone.py", "tests/test_push_recovery.py"],
                       env={**os.environ, "TL_TEST_PG": f"host={socket} user=postgres dbname=runtime_memory"},
                       cwd=ROOT / "agent-service", check=True)
        subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_checkpoint_restart.py", "tests/test_background.py"],
                       env={**os.environ, "TL_TEST_PG": f"host={socket} user=postgres dbname=postgres"},
                       cwd=ROOT / "agent-service", check=True)


if __name__ == "__main__":
    main()
