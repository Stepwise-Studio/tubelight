"""Migrate a synthetic hosted fixture into a fresh portable DB, with no live endpoints."""
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from runpy import run_path
import time
from tempfile import TemporaryDirectory
from uuid import UUID

from records import TABLES, migrate
from verify_restore import audit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
fixture = run_path(str(ROOT / "agent-service/scripts/restore_drill.py"))
docker = fixture["docker"]
permitted = run_path(str(ROOT / "agent-service/app/portable_start.py"))["permitted"]


@contextmanager
def cluster(socket):
    # Only this subdirectory of the private temporary root is shared with postgres.
    Path(socket).mkdir()
    Path(socket).chmod(0o777)
    cid = docker("run", "--rm", "-d", "-v", f"{socket}:/check", "--network", "none", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
                 fixture["IMAGE"], "-c", "wal_level=logical",
                 "-c", "unix_socket_directories=/var/run/postgresql,/check").decode().strip()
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
        yield sql, cid
    finally:
        docker("rm", "-f", cid)


def check_attachments(source, target, connections):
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
        mapping = json.dumps({f"subject-{i}": value for i, value in enumerate(fixture["OWNERS"])})
        issuer = "https://provider.example/realm"
        inventory_file = Path(tmp) / "manifest.json"

        def reject_restore(reason, identities=mapping):
            try:
                audit(*connections, identities, destination, inventory_file, issuer=issuer)
            except ValueError as error:
                if reason not in str(error):
                    raise
            else:
                raise RuntimeError(f"Expected rejection: {reason}")

        reject_restore("one identity", json.dumps({"only": fixture["OWNERS"][0]}))
        reject_restore("Duplicate", '{"same":"a","same":"b"}')
        wrong_size = "update public.messages set meta=jsonb_set(meta, '{attachments,1,size}', '12345')"
        for database in (source, target):
            database(wrong_size)
        reject_restore("size mismatch")
        for database in (source, target):
            database("update public.messages set meta=meta #- '{attachments,1,size}'")
        original = inventory_file.read_bytes()
        entries = json.loads(original)
        key = next(iter(entries))
        path = destination / key
        payload = path.read_bytes()
        path.write_bytes(b"x" * len(payload))
        reject_restore("bytes differ")
        path.unlink()
        del entries[key]
        inventory_file.write_text(json.dumps(entries))
        reject_restore("Missing message attachment")
        path.write_bytes(payload)
        inventory_file.write_bytes(original)
        target("update public.messages set text='changed'")
        reject_restore("differ in public.messages")
        target("update public.messages set text='hello ' || owner_id")
        env = dict(os.environ, TL_SOURCE_DSN=connections[0], TL_STAGING_DSN=connections[1],
                   TL_OAUTH_OWNERS=mapping, TL_OAUTH_ISSUER=issuer)
        api_dsn = connections[1].replace("user=postgres", "user=tl_memory")
        assert not permitted(api_dsn, mapping, issuer)

        def verify_cli(status, settings, *options):
            result = subprocess.run([sys.executable, HERE / "verify_restore.py",
                                     "--attachments", destination, "--manifest", inventory_file, *options],
                                    env=settings, capture_output=True, check=False)
            assert result.returncode == status, result.stderr
            if status == 1:
                assert b"private-subject" not in result.stderr and not result.stdout
                return None
            return json.loads(result.stdout)

        verify_cli(1, {**env, "TL_OAUTH_OWNERS": '{"private-subject":"invalid"}'})
        report = verify_cli(2, env, "--activate")
        assert not permitted(api_dsn, mapping, issuer)
        assert "review_id" not in report
        assert report["review_required"] and report["excluded_source_tables"]["public.unmigrated_sample"] == 1
        assert report["mapped_profiles"] == 2 and report["referenced"] == 4
        assert report["pending_approvals"] == 2 and report["enabled_rules"] == 2
        source("drop table public.unmigrated_sample")
        # Simulate a separate, quiescent fixture. The verifier itself never resolves work.
        for database in (source, target):
            database("""update public.event_rules set enabled=false;
                        update public.approvals set status='expired';
                        update public.runs set status='cancelled'""")
        clean = verify_cli(0, env)
        assert not clean["review_required"] and not permitted(api_dsn, mapping, issuer)
        path.write_bytes(b"x" * len(payload))
        verify_cli(1, env, "--activate")
        assert not permitted(api_dsn, mapping, issuer)
        path.write_bytes(payload)
        source("create table public.unmigrated_sample as select 1 as id")
        review = verify_cli(2, env)["review_id"]
        source("insert into public.unmigrated_sample values (2)")
        verify_cli(1, env, "--activate", "--reviewed", review)
        assert not permitted(api_dsn, mapping, issuer)
        review = verify_cli(2, env)["review_id"]
        assert verify_cli(0, env, "--activate", "--reviewed", review)["activated"]
        source("drop table public.unmigrated_sample")
        assert permitted(api_dsn, mapping, issuer, attachments=destination)
        missing = destination.with_name("missing-restored-attachments")
        assert not permitted(api_dsn, mapping, issuer, attachments=missing)
        assert not missing.exists()
        missing.symlink_to(destination, target_is_directory=True)
        assert not permitted(api_dsn, mapping, issuer, attachments=missing)
        missing.unlink()
        assert not permitted(api_dsn, mapping.replace("subject-0", "changed"), issuer)
        assert not permitted(api_dsn, mapping, issuer + "-other")
        verify_cli(1, env, "--activate")
        print("Verified startup hold, explicit activation and mapping binding")
        print("Verified staged database, owner coverage, attachment references and pending work")

        for row in target(paths).splitlines():
            owner, key = row.split("|")
            data = store["read_verified"](store["object_path"](destination, key), *manifest.pop(key))
            if not key.startswith(owner + "/") or data != f"attachment for {key}".encode():
                raise RuntimeError("Owner attachment mismatch")
        if manifest:
            raise RuntimeError("Missing attachment references")


def main():
    migrations = sorted((ROOT / "supabase/migrations").glob("*.sql"))
    schema = (ROOT / "agent-service/app/memory_schema.sql").read_text()
    memory = "set search_path=langgraph,public,extensions;" + schema
    with (TemporaryDirectory() as tmp, cluster(tmp + "/src") as (source, original_id),
          cluster(tmp + "/dst") as (target, _), cluster(tmp + "/archive") as (restored, archive_id)):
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
        for name, path in [("009.sql", ROOT / "supabase/migrations/0012_dispatch_checkpoint.sql"),
                           ("007.sql", ROOT / "agent-service/app/memory_schema.sql"),
                           ("001.sql", HERE / "001.sql"), ("002.sql", ROOT / "supabase/migrations/0007_device_pairings.sql"), ("003.sql", ROOT / "supabase/migrations/0008_atomic_message_runs.sql"),
                           ("004.sql", ROOT / "supabase/migrations/0009_pending_dispatch.sql"),
                           ("006.sql", ROOT / "supabase/migrations/0011_atomic_project.sql"),
                           ("005.sql", ROOT / "supabase/migrations/0010_approval_handoff.sql")]:
            bootstrap = bootstrap.replace(r"\ir " + name, path.read_text())
        owner = fixture["OWNERS"][0]
        target(f"\\setenv TL_OWNER {owner}\n\\setenv TL_RECORDS_PASSWORD fixture\n"
               "\\setenv TL_RESTORE_PENDING 1\n\\setenv TL_MEMORY_PASSWORD fixture\n" + bootstrap)
        if target("select count(*) from pg_namespace where nspname in ('auth','storage','realtime')").strip() != "0":
            raise RuntimeError("Unexpected hosted schemas")

        connections = [f"host={tmp}/{name} user=postgres dbname=postgres" for name in ("src", "dst")]
        assert target("select state from tubelight.restore_state").strip() == "waiting"
        before = target("select to_jsonb(p) from profiles p")
        source("create table public.unmapped_fixture(id int); insert into public.unmapped_fixture values (1)")
        report = migrate(*connections, UUID(owner), inspect_only=True)
        assert report["excluded_source_tables"]["public.unmapped_fixture"] == 1
        assert set(report["relation_bytes"]) == set(TABLES)
        assert report["required_free_bytes"] > sum(report["relation_bytes"].values())
        capacity = 1024**3

        def expect_rejection(reason, available=capacity, reviewed=None):
            try:
                migrate(*connections, UUID(owner), free_bytes=available, commit=True, reviewed=reviewed)
            except ValueError as error:
                if reason not in str(error):
                    raise
            else:
                raise RuntimeError(f"Missing rejection: {reason}")
            if target("select to_jsonb(p) from profiles p") != before or target("select id from threads"):
                raise RuntimeError("Failed transfer left partial records")

        expect_rejection("Review excluded")
        source("insert into public.unmapped_fixture values (2)")
        expect_rejection("Review excluded", reviewed=report)
        source("drop table public.unmapped_fixture")
        expect_rejection("Review excluded", reviewed=report)
        source("alter table messages add column future_field text")
        expect_rejection("Schema mismatch")
        source("alter table messages drop column future_field")
        source("update messages set owner_id=(select id from profiles where id<>messages.owner_id limit 1)")
        expect_rejection("Cross-owner reference")
        source("update messages m set owner_id=t.owner_id from threads t where m.thread_id=t.id")
        source("""update messages set meta=jsonb_set(meta,'{attachments,1,path}',
                  to_jsonb(owner_id::text || '/../other'))""")
        expect_rejection("Invalid attachment")
        source("""update messages set meta=jsonb_set(meta,'{attachments,1,path}',
                  to_jsonb(owner_id::text || '/second.bin'))""")
        expect_rejection("Insufficient staging capacity", None)
        expect_rejection("Insufficient staging capacity", report["required_free_bytes"] - 1)
        assert target("select state from tubelight.restore_state").strip() == "waiting"
        migrate(*connections, UUID(owner), free_bytes=capacity)
        if target("select to_jsonb(p) from profiles p") != before or target("select id from messages"):
            raise RuntimeError("Dry run changed staging")
        # Match the pre-dispatch hosted layout without touching a live database.
        source("""drop trigger approval_handoff on approvals;
                  alter table approvals drop column resume_action;
                  alter table runs drop column dispatch_claim;""")
        migrate(*connections, UUID(owner), free_bytes=capacity)
        source("alter table runs drop column dispatch_pending")
        legacy = migrate(*connections, UUID(owner), inspect_only=True)
        assert legacy["waiting_without_pending_decision"] == 0
        source("update approvals set status='rejected' where id=(select id from approvals limit 1)")
        stalled = migrate(*connections, UUID(owner), inspect_only=True)
        assert stalled["waiting_without_pending_decision"] == 1
        expect_rejection("Unresolved waiting")
        source("update approvals set status='pending' where status='rejected'")
        assert set(legacy["normalized_tables"]) == {"public.runs", "public.approvals"}
        source("create table public.unmigrated_sample(id int); insert into public.unmigrated_sample values (1)")
        # Stop writes and restore the entire hosted fixture, including excluded rows,
        # before attempting the portable projection. Only the isolated copy is mutated.
        source("alter database postgres set default_transaction_read_only = on")
        assert source("show transaction_read_only").strip() == "on"
        dump = docker("exec", original_id, "pg_dump", "-Fc", "-U", "postgres", "postgres")
        restored("create role authenticated")
        docker("exec", "-i", archive_id, "pg_restore", "--exit-on-error", "--single-transaction",
               "-U", "postgres", "-d", "postgres", data=dump)
        frozen = source
        for table in (*TABLES, "public.unmigrated_sample", "auth.users", "storage.buckets"):
            rows = f"select to_jsonb(t)::text from {table} t order by 1"
            assert frozen(rows) == restored(rows), table
        source = restored
        connections[0] = f"host={tmp}/archive user=postgres dbname=postgres"
        print("Verified frozen hosted dump and isolated restore including excluded records")
        reviewed = migrate(*connections, UUID(owner), inspect_only=True)
        migrate(*connections, UUID(owner), free_bytes=capacity, commit=True, reviewed=reviewed)
        assert not target("select id from runs where dispatch_pending or dispatch_claim is not null")
        assert not target("select id from approvals where resume_action is not null")
        print("Verified legacy queue defaults without dispatch or approval replay")
        try:
            migrate(*connections, UUID(owner), free_bytes=capacity, commit=True)
        except ValueError as error:
            if "bootstrap owner" not in str(error):
                raise
        else:
            raise RuntimeError("Accepted populated destination")
        target(bootstrap.replace(r"\getenv owner TL_OWNER", f"\\set owner {owner}"))
        count = 0
        for table in TABLES:
            query = f"select to_jsonb(row_data)::text from {table} row_data order by 1"
            original = source(query)
            # Compare all legacy fields independently of the importer projection.
            extra = {"public.runs": ["dispatch_pending", "dispatch_claim"],
                     "public.approvals": ["resume_action"]}.get(table, [])
            projection = "to_jsonb(row_data)" + "".join(f" - '{key}'" for key in extra)
            if original != target(query.replace("to_jsonb(row_data)", f"({projection})")):
                raise RuntimeError(f"Mismatch in {table}")
            count += len(original.splitlines())
        check_attachments(source, target, connections)
        assert frozen("select id from public.unmigrated_sample").strip() == "1"
        assert frozen("select count(*) from approvals where status='pending'").strip() == "2"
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
