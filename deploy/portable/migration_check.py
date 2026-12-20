"""Migrate a synthetic hosted fixture into a fresh portable DB, with no live endpoints."""
import ast
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from runpy import run_path
import time
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
fixture = run_path(str(ROOT / "agent-service/scripts/restore_drill.py"))
docker = fixture["docker"]
TABLES = (
    "public.profiles", "public.teammates", "public.projects", "public.project_members",
    "public.threads", "public.runs", "public.messages", "public.approvals", "public.activity",
    "public.event_rules", "public.events", "langgraph.mem_episodes", "langgraph.mem_entities",
    "langgraph.mem_entity_ids", "langgraph.mem_facts", "langgraph.mem_fact_sources",
)


@contextmanager
def cluster():
    cid = docker("run", "--rm", "-d", "--network", "none", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
                 fixture["IMAGE"], "-c", "wal_level=logical").decode().strip()
    try:
        for _ in range(60):
            if docker("exec", cid, "sh", "-c", "pg_isready -h 127.0.0.1 -U postgres || true").endswith(b"accepting connections\n"):
                break
            time.sleep(.5)
        else:
            raise RuntimeError("Disposable cluster unavailable")

        def sql(query):
            return docker("exec", "-i", cid, "psql", "-XqAt", "-U", "postgres", "-v", "ON_ERROR_STOP=1",
                          data=query.encode()).decode()
        yield sql
    finally:
        docker("rm", "-f", cid)


def check_attachments(source, target):
    store = run_path(str(ROOT / "agent-service/tubelight_storage/__init__.py"))
    paths = """select distinct owner_id, item->>'path' from public.messages
               cross join lateral jsonb_array_elements(meta->'attachments') item order by 1, 2"""
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "source"
        destination = Path(tmp) / "portable"
        manifest = {}
        for row in source(paths).splitlines():
            owner, key = row.split("|")
            if key not in (owner + "/same.txt", owner + "/second.bin"):
                raise RuntimeError("Unexpected source attachment key")
            data = f"attachment for {key}".encode()
            manifest[key] = (len(data), fixture["digest"](data))
            (root / owner).mkdir(parents=True, exist_ok=True)
            store["publish"](store["object_path"](root, key), data)
        owners = Path(tmp) / "owners"
        owners.write_text(target("select id from public.profiles order by id"))

        def run(operation, directory, *extra):
            subprocess.run([sys.executable, "-m", "tubelight_storage.transfer", operation, directory,
                            Path(tmp) / "manifest.json", "--owners", owners, *extra],
                           cwd=ROOT / "agent-service", check=True)

        run("inventory", root)
        run("copy", root, "--destination", destination)
        run("verify", destination)
        for row in target(paths).splitlines():
            owner, key = row.split("|")
            data = store["read_verified"](store["object_path"](destination, key), *manifest.pop(key))
            if not key.startswith(owner + "/") or data != f"attachment for {key}".encode():
                raise RuntimeError("Owner attachment mismatch")
        if manifest:
            raise RuntimeError("Missing attachment references")


def main():
    migrations = sorted((ROOT / "supabase/migrations").glob("*.sql"))
    tree = ast.parse((ROOT / "agent-service/app/mem.py").read_text())
    schema = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                  and getattr(n.targets[0], "id", "") == "SCHEMA")
    memory = "set search_path=langgraph,public,extensions;" + schema
    with cluster() as source, cluster() as target:
        source(fixture["BOOT"])
        for migration in migrations:
            source(migration.read_text())
        source(memory)
        for owner in fixture["OWNERS"]:
            source(f"insert into auth.users values ('{owner}','fixture@example.invalid','{{}}')")
        source(fixture["SEED"])
        source("""update messages set meta = jsonb_set(meta, '{attachments}',
                  (meta->'attachments') || jsonb_build_array(jsonb_build_object(
                  'path',owner_id || '/second.bin')))""")

        bootstrap = (HERE / "bootstrap.sql").read_text()
        for name, path in [("001.sql", HERE / "001.sql"), ("002.sql", ROOT / "supabase/migrations/0007_device_pairings.sql"), ("003.sql", ROOT / "supabase/migrations/0008_atomic_message_runs.sql"),
                           ("004.sql", ROOT / "supabase/migrations/0009_pending_dispatch.sql"),
                           ("006.sql", ROOT / "supabase/migrations/0011_atomic_project.sql"),
                           ("005.sql", ROOT / "supabase/migrations/0010_approval_handoff.sql")]:
            bootstrap = bootstrap.replace(r"\ir " + name, path.read_text())
        owner = fixture["OWNERS"][0]
        target(f"\\setenv TL_OWNER {owner}\n\\setenv TL_RECORDS_PASSWORD fixture\n"
               "\\setenv TL_MEMORY_PASSWORD fixture\n" + bootstrap)
        target("set role tl_memory;" + memory)
        if target("select count(*) from pg_namespace where nspname in ('auth','storage','realtime')").strip() != "0":
            raise RuntimeError("Unexpected hosted schemas")

        # Fixture-only transfer. Keep FK checks active and avoid synthesizing new threads.
        batch = ["begin;", f"delete from public.profiles where id='{owner}';"]
        for table in TABLES:
            data = source(f"copy {table} to stdout;")
            batch.extend([f"alter table {table} disable trigger user;", f"copy {table} from stdin;",
                          data + r"\.", f"alter table {table} enable trigger user;"])
        target("\n".join(batch + ["commit;"]))
        target(bootstrap.replace(r"\getenv owner TL_OWNER", f"\\set owner {owner}"))
        count = 0
        for table in TABLES:
            query = f"select to_jsonb(row_data)::text from {table} row_data order by 1"
            original = source(query)
            if original != target(query):
                raise RuntimeError(f"Mismatch in {table}")
            count += len(original.splitlines())
        check_attachments(source, target)
        target(f"""
        begin;
        set role tl_records;
        do $$
        declare
          member uuid := (select id from teammates where owner_id = '{owner}' limit 1);
          result jsonb;
          before_count integer := (select count(*) from projects);
        begin
          result := create_workspace_project('{owner}', 'Denied', '', '#123456', null,
              array[member, (select id from teammates where owner_id <> '{owner}' limit 1)]);
          if result is not null or (select count(*) from projects) <> before_count then
            raise exception 'Cross-owner creation was not rejected atomically';
          end if;
          result := create_workspace_project('{owner}', 'Valid', '', '#123456', null, array[member]);
          if result is null or not exists(select from project_members where project_id=(result->>'id')::uuid
              and teammate_id=member and owner_id='{owner}') or not exists(
              select from threads where id='proj:' || (result->>'id') and owner_id='{owner}') then
            raise exception 'Missing project, membership or thread';
          end if;
        end $$;
        rollback;
        """)
        print(f"Verified {count} rows in {len(TABLES)} tables after bootstrap replay without hosted schemas")


if __name__ == "__main__":
    main()
